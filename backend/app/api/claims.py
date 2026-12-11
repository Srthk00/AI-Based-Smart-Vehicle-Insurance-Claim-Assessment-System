import base64
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, UploadFile, File, Form, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from backend.app.db.database import get_db
from backend.app.db.models import Claim, ClaimPhoto, ClaimLineItem, ClaimOverride, ClaimAuditLog, Policy, User
from backend.app.api.auth import get_current_user, require_user, require_roles
from backend.app.schemas.claim import (
    ClaimSubmissionRequest,
    ClaimResponse,
    OverrideRequest,
    FinalDecisionRequest,
    RejectClaimRequest,
    AuthorizeClaimRequest,
    AssignClaimRequest,
    SurveyReportRequest,
)
from backend.app.services.storage import storage_service
from backend.app.services.orchestrator import run_claim_assessment_pipeline
from backend.app.core.config import settings

router = APIRouter(prefix="/claims", tags=["Claims"])

@router.post("/submit", status_code=status.HTTP_202_ACCEPTED)
def submit_claim(
    request: ClaimSubmissionRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user),
):
    """
    Submits a vehicle insurance claim. Returns 202 Accepted.
    Assessment executes asynchronously via FastAPI BackgroundTasks.
    """
    claim_id = str(uuid.uuid4())

    # Check policy deductible
    policy = db.query(Policy).filter_by(policy_id=request.policy_id).first()
    deductible = policy.deductible if policy else Decimal("1000.00")

    inc_dt = request.incident.date_time if request.incident else None
    inc_lat = request.incident.location.lat if (request.incident and request.incident.location) else None
    inc_lng = request.incident.location.lng if (request.incident and request.incident.location) else None
    inc_desc = request.incident.description if request.incident else None

    claim = Claim(
        claim_id=claim_id,
        claim_number=f"CLM-{uuid.uuid4().hex[:8].upper()}",
        policy_id=request.policy_id,
        customer_id=current_user.user_id if current_user else None,
        incident_date_time=inc_dt,
        incident_location_lat=inc_lat,
        incident_location_lng=inc_lng,
        incident_description=inc_desc,
        vehicle_reg_no=request.vehicle.registration_no,
        vehicle_tier=request.vehicle.tier.upper(),
        status="PENDING",
        deductible=deductible,
        subtotal=Decimal("0.00"),
        payable_amount=Decimal("0.00")
    )
    db.add(claim)
    db.flush()

    # Save photos
    for p in request.photos:
        s3_key = p.s3_key
        if p.base64_data:
            # Decode and write to storage
            try:
                img_data = base64.b64decode(p.base64_data)
                storage_service.put_file(img_data, s3_key, "image/jpeg")
            except Exception as e:
                print(f"[API] Error writing base64 image: {e}")
        elif not storage_service.file_exists(s3_key):
            # Create a blank image file if not present for test simulation
            blank_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf\x00\xff\xd9"
            storage_service.put_file(blank_jpg, s3_key, "image/jpeg")

        photo_rec = ClaimPhoto(
            claim_id=claim_id,
            s3_key=s3_key
        )
        db.add(photo_rec)

    db.commit()

    # Trigger async background assessment
    background_tasks.add_task(
        run_claim_assessment_pipeline,
        claim_id=claim_id,
        simulated_parts=request.simulated_parts,
        simulated_damages=request.simulated_damages
    )

    return {
        "claim_id": claim_id,
        "status": "SUBMITTED",
        "message": "Claim received and queued for automated assessment."
    }

@router.post("/submit-multipart", status_code=status.HTTP_202_ACCEPTED)
async def submit_claim_multipart(
    background_tasks: BackgroundTasks,
    policy_id: str = Form(...),
    registration_no: str = Form(...),
    vehicle_tier: str = Form("SEDAN"),
    incident_description: Optional[str] = Form(None),
    incident_date_time: Optional[str] = Form(None),
    photos: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user),
):
    """Submits claim via multipart/form-data with uploaded photo files."""
    claim_id = str(uuid.uuid4())

    policy = db.query(Policy).filter_by(policy_id=policy_id).first()
    deductible = policy.deductible if policy else Decimal("1000.00")

    inc_dt = None
    if incident_date_time:
        try:
            inc_dt = datetime.fromisoformat(incident_date_time)
        except Exception:
            inc_dt = datetime.now(timezone.utc)

    claim = Claim(
        claim_id=claim_id,
        claim_number=f"CLM-{uuid.uuid4().hex[:8].upper()}",
        policy_id=policy_id,
        customer_id=current_user.user_id if current_user else None,
        incident_date_time=inc_dt,
        incident_description=incident_description,
        vehicle_reg_no=registration_no,
        vehicle_tier=vehicle_tier.upper(),
        status="PENDING",
        deductible=deductible
    )
    db.add(claim)
    db.flush()

    max_bytes = settings.MAX_UPLOAD_FILE_SIZE_MB * 1024 * 1024

    for idx, upload in enumerate(photos):
        content = await upload.read()

        if len(content) > max_bytes:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"Photo '{upload.filename}' is "
                    f"{len(content) / (1024 * 1024):.1f}MB, which exceeds the "
                    f"{settings.MAX_UPLOAD_FILE_SIZE_MB}MB limit per photo."
                )
            )

        content_type = (upload.content_type or "").lower()
        if content_type not in settings.ALLOWED_UPLOAD_CONTENT_TYPES:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=(
                    f"Photo '{upload.filename}' has unsupported type "
                    f"'{content_type or 'unknown'}'. Allowed types: "
                    f"{', '.join(settings.ALLOWED_UPLOAD_CONTENT_TYPES)}."
                )
            )

        s3_key = f"uploads/{policy_id}/{claim_id}_{idx}_{upload.filename}"
        storage_service.put_file(content, s3_key, upload.content_type or "image/jpeg")

        photo_rec = ClaimPhoto(
            claim_id=claim_id,
            s3_key=s3_key
        )
        db.add(photo_rec)

    db.commit()

    background_tasks.add_task(
        run_claim_assessment_pipeline,
        claim_id=claim_id
    )

    return {
        "claim_id": claim_id,
        "status": "SUBMITTED",
        "message": f"Claim received with {len(photos)} photo(s) and queued for assessment."
    }

def _record_audit_log(
    db: Session,
    claim_id: str,
    user: Optional[User],
    action: str,
    previous_status: Optional[str],
    new_status: str,
    details: Optional[dict] = None,
) -> None:
    db.add(
        ClaimAuditLog(
            claim_id=claim_id,
            user_id=user.user_id if user else None,
            user_role=user.role if user else "SYSTEM",
            action=action,
            previous_status=previous_status,
            new_status=new_status,
            details=details or {},
        )
    )


def _serialize_claim(c: Claim) -> ClaimResponse:
    return ClaimResponse(
        claim_id=c.claim_id,
        claim_number=c.claim_number,
        policy_id=c.policy_id,
        customer_id=c.customer_id,
        assigned_middle_man_id=c.assigned_middle_man_id,
        assigned_surveyer_id=c.assigned_surveyer_id,
        incident_date_time=c.incident_date_time,
        incident_location_lat=c.incident_location_lat,
        incident_location_lng=c.incident_location_lng,
        incident_description=c.incident_description,
        vehicle_reg_no=c.vehicle_reg_no,
        vehicle_tier=c.vehicle_tier,
        status=c.status,
        survey_report=c.survey_report,
        rejection_reason=c.rejection_reason,
        rejected_by=c.rejected_by,
        rejected_at=c.rejected_at,
        authorized_by=c.authorized_by,
        authorized_at=c.authorized_at,
        ai_assessment_jsonb=c.ai_assessment_jsonb,
        subtotal=c.subtotal,
        deductible=c.deductible,
        payable_amount=c.payable_amount,
        decision=c.decision,
        decision_reasons=c.decision_reasons or [],
        fraud_score=c.fraud_score,
        photo_validation_passed=c.photo_validation_passed,
        created_at=c.created_at,
        updated_at=c.updated_at,
        photos=[
            {
                "photo_id": p.photo_id,
                "s3_key": p.s3_key,
                "overlay_s3_key": p.overlay_s3_key,
                "blur_score": p.blur_score,
                "phash": p.phash,
                "exif_data": p.exif_data,
            }
            for p in c.photos
        ],
        line_items=[
            {
                "line_id": li.line_id,
                "part_name": li.part_name,
                "damage_type": li.damage_type,
                "severity_band": li.severity_band,
                "decision": li.decision,
                "base_cost": li.base_cost,
                "labor_hrs": li.labor_hrs,
                "labor_cost": li.labor_cost,
                "line_total": li.line_total,
                "part_confidence": li.part_confidence,
                "damage_confidence": li.damage_confidence,
                "is_structural_part": li.is_structural_part,
                "rate_row_found": li.rate_row_found,
                "unattributed": li.unattributed,
            }
            for li in c.line_items
        ],
        overrides=[
            {
                "override_id": o.override_id,
                "surveyor_id": o.surveyor_id,
                "previous_assessment": o.previous_assessment,
                "override_data": o.override_data,
                "reason": o.reason,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
            for o in c.overrides
        ],
        audit_logs=[
            {
                "audit_id": a.audit_id,
                "user_id": a.user_id,
                "user_role": a.user_role,
                "action": a.action,
                "previous_status": a.previous_status,
                "new_status": a.new_status,
                "details": a.details,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in sorted(c.audit_logs, key=lambda x: x.created_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        ],
    )


def _check_claim_access(claim: Claim, user: User) -> None:
    role = user.role.upper()
    if role == "ADMIN":
        return
    if role == "CUSTOMER":
        if claim.customer_id != user.user_id:
            raise HTTPException(status_code=403, detail="You can only access your own claims")
        return
    if role == "MIDDLE_MAN":
        if claim.assigned_middle_man_id not in (None, user.user_id):
            raise HTTPException(status_code=403, detail="Claim is assigned to another processor")
        return
    if role == "SURVEYER":
        if claim.assigned_surveyer_id not in (None, user.user_id):
            raise HTTPException(status_code=403, detail="Claim is assigned to another surveyer")
        return
    raise HTTPException(status_code=403, detail="Insufficient permissions")


@router.get("/", response_model=List[ClaimResponse])
def list_claims(
    status_filter: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    """Lists claims scoped by the authenticated user's role."""
    query = db.query(Claim)
    role = current_user.role.upper()
    if role == "CUSTOMER":
        query = query.filter(Claim.customer_id == current_user.user_id)
    elif role == "SURVEYER":
        query = query.filter(
            (Claim.assigned_surveyer_id == current_user.user_id)
            | (Claim.status == "SURVEY_PENDING")
        )
    elif role == "MIDDLE_MAN":
        query = query.filter(
            (Claim.assigned_middle_man_id == current_user.user_id)
            | (Claim.assigned_middle_man_id.is_(None))
        )

    if status_filter:
        query = query.filter(Claim.status == status_filter.upper())
    claims = query.order_by(Claim.created_at.desc()).all()
    return [_serialize_claim(c) for c in claims]


@router.get("/{claim_id}", response_model=ClaimResponse)
def get_claim_detail(
    claim_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    """Retrieves full claim detail, assessment, line items, and audit trail."""
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")
    _check_claim_access(c, current_user)
    return _serialize_claim(c)


require_surveyor = require_roles("ADMIN", "SURVEYER", "MIDDLE_MAN")


@router.post("/{claim_id}/override")
def record_surveyor_override(
    claim_id: str,
    request: OverrideRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_surveyor),
):
    """
    Surveyor overrides AI assessment: adjusts line items or financial totals,
    records surveyor ID, and preserves previous assessment state in claim_overrides.
    """
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")

    # Snapshot current state for audit trail
    previous_state = {
        "status": c.status,
        "decision": c.decision,
        "subtotal": str(c.subtotal),
        "deductible": str(c.deductible),
        "payable_amount": str(c.payable_amount),
        "line_items": [
            {
                "line_id": li.line_id,
                "part_name": li.part_name,
                "damage_type": li.damage_type,
                "severity_band": li.severity_band,
                "decision": li.decision,
                "line_total": str(li.line_total)
            }
            for li in c.line_items
        ]
    }

    override_data = {}

    # Update line items if provided
    if request.updated_line_items:
        new_subtotal = Decimal("0.00")
        for updated in request.updated_line_items:
            line_id = updated.get("line_id")
            if line_id:
                li = db.query(ClaimLineItem).filter_by(line_id=line_id, claim_id=claim_id).first()
                if li:
                    if "decision" in updated:
                        li.decision = updated["decision"]
                    if "base_cost" in updated:
                        li.base_cost = Decimal(str(updated["base_cost"]))
                    if "labor_hrs" in updated:
                        li.labor_hrs = Decimal(str(updated["labor_hrs"]))
                    if "labor_cost" in updated:
                        li.labor_cost = Decimal(str(updated["labor_cost"]))
                    if "line_total" in updated:
                        li.line_total = Decimal(str(updated["line_total"]))
                    new_subtotal += li.line_total
        
        c.subtotal = new_subtotal
        c.payable_amount = max(new_subtotal - c.deductible, Decimal("0.00"))
        override_data["updated_line_items"] = request.updated_line_items
        override_data["recalculated_subtotal"] = str(c.subtotal)
        override_data["recalculated_payable"] = str(c.payable_amount)

    if request.updated_subtotal is not None:
        c.subtotal = request.updated_subtotal
        c.payable_amount = max(c.subtotal - c.deductible, Decimal("0.00"))
        override_data["forced_subtotal"] = str(request.updated_subtotal)

    if request.decision:
        c.decision = request.decision
        override_data["decision"] = request.decision

    c.status = "SURVEYOR_REVIEWED"

    # Save to claim_overrides table
    override_record = ClaimOverride(
        claim_id=claim_id,
        surveyor_id=request.surveyor_id,
        previous_assessment=previous_state,
        override_data=override_data,
        reason=request.reason
    )
    db.add(override_record)
    db.commit()

    return {
        "status": "success",
        "message": "Surveyor override recorded with full audit trail.",
        "override_id": override_record.override_id
    }

@router.post("/{claim_id}/reject")
def reject_claim(
    claim_id: str,
    request: RejectClaimRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "MIDDLE_MAN")),
):
    """Rejects a claim, records reason, user, timestamp, and audit log."""
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")
    if c.status in ("AUTHORIZED", "REJECTED"):
        raise HTTPException(status_code=400, detail=f"Cannot reject a claim in {c.status} status")

    prev_status = c.status
    c.status = "REJECTED"
    c.decision = "REJECTED"
    c.rejection_reason = request.reason.strip()
    c.rejected_by = current_user.user_id
    c.rejected_at = datetime.now(timezone.utc)

    _record_audit_log(
        db,
        claim_id,
        current_user,
        action="REJECT_CLAIM",
        previous_status=prev_status,
        new_status="REJECTED",
        details={"reason": c.rejection_reason},
    )
    db.commit()
    db.refresh(c)
    return {
        "status": "success",
        "claim_id": claim_id,
        "final_status": c.status,
        "rejected_by": current_user.user_id,
        "rejected_at": c.rejected_at.isoformat(),
        "message": "Claim rejected successfully.",
    }


@router.post("/{claim_id}/authorize")
def authorize_claim(
    claim_id: str,
    request: AuthorizeClaimRequest = AuthorizeClaimRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN")),
):
    """Signs and authorizes a claim payout (ADMIN only)."""
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")
    if c.status == "REJECTED":
        raise HTTPException(status_code=400, detail="Cannot authorize a rejected claim")
    if c.status == "AUTHORIZED":
        raise HTTPException(status_code=400, detail="Claim is already authorized")

    prev_status = c.status
    c.status = "AUTHORIZED"
    c.decision = "AUTHORIZED"
    c.authorized_by = current_user.user_id
    c.authorized_at = datetime.now(timezone.utc)

    _record_audit_log(
        db,
        claim_id,
        current_user,
        action="AUTHORIZE_CLAIM",
        previous_status=prev_status,
        new_status="AUTHORIZED",
        details={"remarks": request.remarks or "Signed & authorized by Admin"},
    )
    db.commit()
    db.refresh(c)
    return {
        "status": "success",
        "claim_id": claim_id,
        "final_status": c.status,
        "authorized_by": current_user.user_id,
        "authorized_at": c.authorized_at.isoformat(),
        "message": "Claim signed and authorized successfully.",
    }


@router.post("/{claim_id}/assign")
def assign_claim(
    claim_id: str,
    request: AssignClaimRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "MIDDLE_MAN")),
):
    """Assigns a claim to a middle man or surveyer and advances workflow status."""
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")

    prev_status = c.status
    if request.assigned_middle_man_id is not None:
        c.assigned_middle_man_id = request.assigned_middle_man_id
    if request.assigned_surveyer_id is not None:
        c.assigned_surveyer_id = request.assigned_surveyer_id
        if not request.next_status:
            c.status = "SURVEY_PENDING"
    if request.next_status:
        allowed_next = {"UNDER_REVIEW", "SURVEY_PENDING", "APPROVED"}
        if request.next_status.upper() not in allowed_next:
            raise HTTPException(status_code=400, detail=f"Invalid next_status: {request.next_status}")
        c.status = request.next_status.upper()

    _record_audit_log(
        db,
        claim_id,
        current_user,
        action="ASSIGN_CLAIM",
        previous_status=prev_status,
        new_status=c.status,
        details={
            "assigned_middle_man_id": c.assigned_middle_man_id,
            "assigned_surveyer_id": c.assigned_surveyer_id,
        },
    )
    db.commit()
    return {"status": "success", "claim_id": claim_id, "new_status": c.status}


@router.post("/{claim_id}/survey")
def submit_survey_report(
    claim_id: str,
    request: SurveyReportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("SURVEYER", "ADMIN")),
):
    """Submits survey findings and moves claim to SURVEY_COMPLETED."""
    c = db.query(Claim).filter_by(claim_id=claim_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Claim not found")
    _check_claim_access(c, current_user)

    prev_status = c.status
    c.survey_report = request.survey_report.strip()
    c.status = "SURVEY_COMPLETED"

    _record_audit_log(
        db,
        claim_id,
        current_user,
        action="SUBMIT_SURVEY",
        previous_status=prev_status,
        new_status="SURVEY_COMPLETED",
        details={"notes": request.notes},
    )
    db.commit()
    return {"status": "success", "claim_id": claim_id, "new_status": c.status}


@router.post("/{claim_id}/decision")
def finalize_claim_decision(
    claim_id: str,
    request: FinalDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("ADMIN", "MIDDLE_MAN")),
):
    """
    Backward-compatible final decision endpoint.
    Enforces ADMIN for AUTHORIZED/APPROVED and ADMIN/MIDDLE_MAN for REJECTED.
    """
    action = request.action.upper()
    if action in ("APPROVED", "AUTHORIZED"):
        if current_user.role.upper() != "ADMIN":
            raise HTTPException(status_code=403, detail="Only ADMIN can authorize/approve claims")
        return authorize_claim(
            claim_id=claim_id,
            request=AuthorizeClaimRequest(remarks=request.remarks),
            db=db,
            current_user=current_user,
        )
    if action == "REJECTED":
        return reject_claim(
            claim_id=claim_id,
            request=RejectClaimRequest(reason=request.remarks or "Rejected by reviewer"),
            db=db,
            current_user=current_user,
        )
    raise HTTPException(status_code=400, detail="Action must be APPROVED, AUTHORIZED, or REJECTED")
