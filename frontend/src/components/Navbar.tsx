import React, { useEffect, useState } from 'react';
import { Shield, Plus, BarChart2, User, LogIn, LogOut } from 'lucide-react';
import { fetchHealth, loginSurveyor, logoutSurveyor } from '../services/api';

interface NavbarProps {
  currentTab: 'surveyor' | 'submit' | 'analytics';
  setCurrentTab: (tab: 'surveyor' | 'submit' | 'analytics') => void;
  pendingCount?: number;
}

export const Navbar: React.FC<NavbarProps> = ({
  currentTab,
  setCurrentTab,
  pendingCount = 0,
}) => {
  const [healthState, setHealthState] = useState<'connected' | 'degraded' | 'disconnected'>('connected');
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [authUser, setAuthUser] = useState<{ username: string; role: string } | null>(() => {
    try {
      const raw = localStorage.getItem('autoclaim_user');
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });
  const [showAuthMenu, setShowAuthMenu] = useState(false);

  const handleDemoLogin = async () => {
    try {
      const res = await loginSurveyor('surveyor1', 'surveyor123');
      setAuthUser({ username: res.username, role: res.role });
      setShowAuthMenu(false);
    } catch {
      // ignore
    }
  };

  const handleLogout = () => {
    logoutSurveyor();
    setAuthUser(null);
    setShowAuthMenu(false);
  };

  useEffect(() => {
    let mounted = true;
    const poll = async () => {
      try {
        const res = await fetchHealth();
        if (!mounted) return;
        setLatencyMs(res.latencyMs);
        if (!res.ok) {
          setHealthState('degraded');
        } else if (res.data?.status === 'healthy') {
          setHealthState('connected');
        } else {
          setHealthState('degraded');
        }
      } catch {
        if (!mounted) return;
        setHealthState('disconnected');
        setLatencyMs(null);
      }
    };
    poll();
    const timer = window.setInterval(poll, 15000);
    return () => {
      mounted = false;
      window.clearInterval(timer);
    };
  }, []);

  const badgeConfig =
    healthState === 'connected'
      ? {
          label: 'BACKEND CONNECTED',
          wrapper: 'bg-emerald-950/40 border-emerald-500/40 shadow-[0_0_15px_rgba(16,185,129,0.2)] hover:border-emerald-400',
          dot: 'bg-emerald-400 shadow-[0_0_8px_#34d399]',
          ping: 'bg-emerald-400',
          text: 'text-emerald-300 group-hover:text-emerald-200',
        }
      : healthState === 'degraded'
      ? {
          label: 'BACKEND DEGRADED',
          wrapper: 'bg-amber-950/40 border-amber-500/40 shadow-[0_0_15px_rgba(245,158,11,0.2)] hover:border-amber-400',
          dot: 'bg-amber-400 shadow-[0_0_8px_#fbbf24]',
          ping: 'bg-amber-400',
          text: 'text-amber-300 group-hover:text-amber-200',
        }
      : {
          label: 'BACKEND OFFLINE',
          wrapper: 'bg-rose-950/40 border-rose-500/40 shadow-[0_0_15px_rgba(244,63,94,0.2)] hover:border-rose-400',
          dot: 'bg-rose-400 shadow-[0_0_8px_#fb7185]',
          ping: 'bg-rose-400',
          text: 'text-rose-300 group-hover:text-rose-200',
        };

  return (
    <header
      id="appHeader"
      className="fixed top-0 left-0 right-0 z-50 bg-[#0B0F19]/85 backdrop-blur-xl border-b border-white/[0.08] shadow-[0_4px_24px_rgba(0,0,0,0.5)]"
    >
      <div className="h-16 max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-4">
        {/* Brand & Section Switcher */}
        <div className="flex items-center gap-6">
          <div
            onClick={() => setCurrentTab('surveyor')}
            className="flex items-center gap-3 group cursor-pointer"
            id="brandLogoButton"
          >
            <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-blue-600/30 to-cyan-500/20 border border-cyan-400/30 flex items-center justify-center text-cyan-400 shadow-[0_0_18px_rgba(34,211,238,0.25)] group-hover:shadow-[0_0_24px_rgba(34,211,238,0.5)] group-hover:scale-105 transition-all duration-300">
              <Shield className="w-5 h-5 fill-cyan-400/40 text-cyan-300" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-[17px] tracking-tight font-bold text-white group-hover:text-cyan-300 transition-colors">
                  AutoClaim
                </span>
                <span className="px-2 py-0.5 rounded-md bg-blue-600/20 text-blue-400 border border-blue-500/30 font-mono text-[11px] font-bold tracking-wider uppercase">
                  AI TRIAGE
                </span>
              </div>
              <p className="text-[11px] text-slate-400 tracking-wide font-medium">
                Smart Vehicle Insurance Assessment Portal
              </p>
            </div>
          </div>

          {/* Navigation Tabs */}
          <nav
            id="navigationTabs"
            className="hidden md:flex items-center p-1 bg-[#070A12]/80 rounded-xl border border-white/[0.08] shadow-inner"
          >
            <button
              id="navSurveyorQueue"
              onClick={() => setCurrentTab('surveyor')}
              className={`flex items-center gap-2 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-all active:scale-95 cursor-pointer ${
                currentTab === 'surveyor'
                  ? 'bg-blue-600 text-white shadow-[0_0_14px_rgba(37,99,235,0.45)] hover:bg-blue-500'
                  : 'text-slate-300 hover:text-white hover:bg-white/[0.07]'
              }`}
            >
              <span>Surveyor Queue</span>
              {pendingCount > 0 && (
                <span className="px-1.5 py-0.5 rounded-full font-mono text-[10px] bg-emerald-400/20 text-emerald-300 border border-emerald-400/40 font-bold animate-pulse">
                  {pendingCount}
                </span>
              )}
            </button>
            <button
              id="navSubmitClaim"
              onClick={() => setCurrentTab('submit')}
              className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition-all active:scale-95 cursor-pointer ${
                currentTab === 'submit'
                  ? 'bg-blue-600 text-white shadow-[0_0_14px_rgba(37,99,235,0.45)]'
                  : 'text-slate-300 hover:text-white hover:bg-white/[0.07]'
              }`}
            >
              <Plus className="w-3.5 h-3.5 text-slate-400" />
              <span>Submit Claim</span>
            </button>
            <button
              id="navAnalyticsAudit"
              onClick={() => setCurrentTab('analytics')}
              className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition-all active:scale-95 cursor-pointer ${
                currentTab === 'analytics'
                  ? 'bg-blue-600 text-white shadow-[0_0_14px_rgba(37,99,235,0.45)]'
                  : 'text-slate-400 hover:text-white hover:bg-white/[0.07]'
              }`}
            >
              <BarChart2 className="w-3.5 h-3.5 text-slate-400" />
              <span>Analytics &amp; Audit</span>
            </button>
          </nav>
        </div>

        {/* Right Profile & Status Indicators */}
        <div className="flex items-center gap-3.5">
          {/* Telemetry Dual-Ring Pulse Beacon */}
          <div
            id="telemetryBeacon"
            className={`hidden sm:flex items-center gap-2.5 px-3 py-1.5 rounded-full border transition-all cursor-pointer group ${badgeConfig.wrapper}`}
            title={
              latencyMs !== null
                ? `Live /health telemetry: ${healthState} (${latencyMs}ms)`
                : `Live /health telemetry: ${healthState}`
            }
          >
            <div className="relative flex h-2.5 w-2.5 items-center justify-center">
              <span className={`beacon-ripple absolute inline-flex h-full w-full rounded-full opacity-60 ${badgeConfig.ping}`}></span>
              <span className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-80 ${badgeConfig.ping}`}></span>
              <span className={`relative inline-flex rounded-full h-2 w-2 ${badgeConfig.dot}`}></span>
            </div>
            <span className={`font-mono text-[11px] font-bold tracking-wider uppercase ${badgeConfig.text}`}>
              {badgeConfig.label}
            </span>
          </div>

          <div className="h-5 w-[1px] bg-white/[0.1] hidden sm:block"></div>

          {/* User Profile Pill */}
          <div className="relative">
            <div
              id="userProfilePill"
              onClick={() => setShowAuthMenu((v) => !v)}
              className="flex items-center gap-2.5 pl-1 group cursor-pointer"
            >
              <div className="text-right hidden xl:block">
                <div className="text-xs font-semibold text-white group-hover:text-blue-300 transition-colors">
                  {authUser ? authUser.username : 'Guest Surveyor'}
                </div>
                <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                  {authUser ? `${authUser.role} • JWT Active` : 'Click to Sign In'}
                </div>
              </div>
              <div className="w-8 h-8 rounded-full bg-gradient-to-tr from-blue-600 to-indigo-600 p-[1px] shadow-[0_0_12px_rgba(37,99,235,0.3)] group-hover:shadow-[0_0_18px_rgba(37,99,235,0.6)] group-hover:scale-105 transition-all">
                <div className="w-full h-full rounded-full bg-[#131929] flex items-center justify-center text-blue-400 group-hover:text-cyan-300 transition-colors">
                  <User className="w-4 h-4" />
                </div>
              </div>
            </div>

            {showAuthMenu && (
              <div className="absolute right-0 mt-2 w-56 rounded-xl bg-[#0F1524] border border-white/10 shadow-2xl p-3 z-50">
                {authUser ? (
                  <button
                    onClick={handleLogout}
                    className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 text-xs font-semibold transition-colors cursor-pointer"
                  >
                    <LogOut className="w-3.5 h-3.5" />
                    <span>Sign Out ({authUser.username})</span>
                  </button>
                ) : (
                  <button
                    onClick={handleDemoLogin}
                    className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold transition-colors cursor-pointer"
                  >
                    <LogIn className="w-3.5 h-3.5" />
                    <span>Demo Login (surveyor1)</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
};
