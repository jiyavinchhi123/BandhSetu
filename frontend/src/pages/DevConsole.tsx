import React, { useState, useEffect, useCallback } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  Activity,
  Server,
  Gauge,
  AlertTriangle,
  BarChart3,
  Building2,
  FileText,
  RefreshCw,
  LogOut,
  ShieldCheck,
  AlertCircle,
  Bell,
  Sliders,
  Users,
  ArrowLeft,
  Menu,
  X,
} from 'lucide-react';
import { Card, Button, Badge, LoadingSpinner, EmptyState } from '../components/ui';
import { usePlatformAuth } from '../context/PlatformAuthContext';
import { formatMailtoHref } from '../utils/formatters';
import {
  api,
  PlatformOverviewData,
  PlatformSystemHealthData,
  PlatformPerformanceData,
  PlatformErrorsData,
  PlatformAlertsData,
  PlatformUsageData,
  PlatformCompanyMetadataItem,
  PlatformAuditLogItem,
  AlertRuleConfigItem,
  PlatformIncidentItem,
  PlatformIncidentDetail,
  PlatformNotificationItem,
  PlatformNotificationSettingsResponse,
  PlatformSaasOverviewData,
  PlatformCompanyDirectoryItem,
  PlatformPermissionCatalogItem,
  PlatformUserProfile,
  PlatformSessionItem,
  PaginatedResponse,
} from '../services/api';

type SectionId =
  | 'overview'
  | 'health'
  | 'performance'
  | 'errors'
  | 'alerts'
  | 'rules'
  | 'usage'
  | 'companies'
  | 'platform_users'
  | 'audit';

export const DevConsole: React.FC = () => {
  const { platformUser, logoutPlatform, hasPermission } = usePlatformAuth();
  const { companyCode, incidentId } = useParams<{ companyCode?: string; incidentId?: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const isAlertsDeepLink = location.pathname.startsWith('/dev-console/alerts') || Boolean(incidentId);

  const [activeSection, setActiveSection] = useState<SectionId>(
    companyCode ? 'companies' : isAlertsDeepLink ? 'alerts' : 'overview'
  );
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState<boolean>(false);
  const [deepLinkedCompany, setDeepLinkedCompany] = useState<PlatformCompanyDirectoryItem | null>(null);
  const [deepLinkError, setDeepLinkError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [overview, setOverview] = useState<PlatformOverviewData | null>(null);
  const [health, setHealth] = useState<PlatformSystemHealthData | null>(null);
  const [performance, setPerformance] = useState<PlatformPerformanceData | null>(null);
  const [perfRange, setPerfRange] = useState<'1h' | '24h' | '7d' | '30d'>('24h');
  const [errorsData, setErrorsData] = useState<PlatformErrorsData | null>(null);
  const [alertsData, setAlertsData] = useState<PlatformAlertsData | null>(null);
  const [incidents, setIncidents] = useState<PlatformIncidentItem[]>([]);
  const [selectedIncident, setSelectedIncident] = useState<PlatformIncidentDetail | null>(null);
  const [incidentNoteText, setIncidentNoteText] = useState<string>('');
  const [incidentRootCause, setIncidentRootCause] = useState<string>('');
  const [incidentResolution, setIncidentResolution] = useState<string>('');
  const [notifications, setNotifications] = useState<PlatformNotificationItem[]>([]);
  const [notifSettings, setNotifSettings] = useState<PlatformNotificationSettingsResponse | null>(null);
  const [alertRules, setAlertRules] = useState<AlertRuleConfigItem[]>([]);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [usage, setUsage] = useState<PlatformUsageData | null>(null);
  const [saasOverview, setSaasOverview] = useState<PlatformSaasOverviewData | null>(null);
  const [companies, setCompanies] = useState<PlatformCompanyMetadataItem[]>([]);
  const [companyDir, setCompanyDir] = useState<PaginatedResponse<PlatformCompanyDirectoryItem> | null>(null);
  const [compSearch, setCompSearch] = useState<string>('');
  const [compStatusFilter, setCompStatusFilter] = useState<string>('');
  const [compDateFrom, setCompDateFrom] = useState<string>('');
  const [compDateTo, setCompDateTo] = useState<string>('');
  const [compPage, setCompPage] = useState<number>(1);
  const [compModal, setCompModal] = useState<{
    company: PlatformCompanyDirectoryItem;
    action: 'approve' | 'reject' | 'suspend' | 'reactivate';
  } | null>(null);
  const [compReason, setCompReason] = useState<string>('');
  const [compPassword, setCompPassword] = useState<string>('');

  const [platformUsers, setPlatformUsers] = useState<PlatformUserProfile[]>([]);
  const [permCatalog, setPermCatalog] = useState<PlatformPermissionCatalogItem[]>([]);
  const [inviteEmail, setInviteEmail] = useState<string>('');
  const [inviteName, setInviteName] = useState<string>('');
  const [permEditUser, setPermEditUser] = useState<PlatformUserProfile | null>(null);
  const [permEditDraft, setPermEditDraft] = useState<string[]>([]);
  const [permConfirmPwd, setPermConfirmPwd] = useState<string>('');
  const [selectedUserSessions, setSelectedUserSessions] = useState<{ user: PlatformUserProfile; sessions: PlatformSessionItem[] } | null>(null);

  const [auditLogs, setAuditLogs] = useState<PlatformAuditLogItem[]>([]);
  const [auditPaged, setAuditPaged] = useState<PaginatedResponse<PlatformAuditLogItem> | null>(null);
  const [auditSearchActor, setAuditSearchActor] = useState<string>('');
  const [auditSearchAction, setAuditSearchAction] = useState<string>('');
  const [auditSearchResult, setAuditSearchResult] = useState<'Success' | 'Blocked' | ''>('');
  const [auditPage, setAuditPage] = useState<number>(1);

  const canHealth = hasPermission('health:read');
  const canLogs = hasPermission('logs:read');
  const canAudit = hasPermission('audit:read') || canLogs;
  const canAlerts = hasPermission('alerts:read') || canLogs;
  const canAcknowledge = hasPermission('alerts:acknowledge');
  const canResolve = hasPermission('alerts:resolve');
  const isOwner = platformUser?.role === 'PLATFORM_OWNER';
  const canCompanies = hasPermission('companies:metadata');
  const canApproveCompanies = isOwner || hasPermission('companies:approve');
  const canPlatformUsers =
    isOwner ||
    hasPermission('platform_users:read') ||
    hasPermission('platform_users:manage') ||
    hasPermission('platform_permissions:manage');
  const canManagePlatformUsers = isOwner || hasPermission('platform_users:manage');
  const canManagePlatformPerms = isOwner || hasPermission('platform_permissions:manage');
  const canRevokePlatformSessions = isOwner || hasPermission('platform_sessions:revoke') || hasPermission('platform_users:manage');

  const allNavItems: { id: SectionId; label: string; icon: React.ReactNode; visible: boolean }[] = [
    { id: 'overview', label: 'Overview', icon: <Activity className="w-4 h-4" />, visible: true },
    { id: 'health', label: 'System Health', icon: <Server className="w-4 h-4" />, visible: canHealth },
    { id: 'performance', label: 'API Performance', icon: <Gauge className="w-4 h-4" />, visible: canHealth },
    { id: 'errors', label: 'Error Monitoring', icon: <AlertTriangle className="w-4 h-4" />, visible: canLogs },
    { id: 'alerts', label: 'Alerts & Incidents', icon: <Bell className="w-4 h-4" />, visible: canAlerts },
    { id: 'rules', label: 'Alert Rules', icon: <Sliders className="w-4 h-4" />, visible: isOwner },
    { id: 'usage', label: 'Usage Analytics', icon: <BarChart3 className="w-4 h-4" />, visible: canCompanies },
    { id: 'companies', label: 'Company Directory', icon: <Building2 className="w-4 h-4" />, visible: canCompanies },
    { id: 'platform_users', label: 'Platform Users', icon: <Users className="w-4 h-4" />, visible: canPlatformUsers },
    { id: 'audit', label: 'Platform Audit Logs', icon: <FileText className="w-4 h-4" />, visible: canAudit },
  ];
  const navItems = allNavItems.filter((item) => item.visible);

  const loadSectionData = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const ov = await api.getPlatformOverview();
      setOverview(ov);

      const tasks: Promise<void>[] = [];
      if (canHealth) {
        tasks.push(api.getPlatformHealth().then(setHealth));
        tasks.push(api.getPlatformPerformance(perfRange).then(setPerformance));
      }
      if (canLogs) {
        tasks.push(api.getPlatformErrors().then(setErrorsData));
      }
      if (canAudit) {
        tasks.push(
          api
            .searchPlatformAuditLogs({
              actor: auditSearchActor || undefined,
              action: auditSearchAction || undefined,
              result: auditSearchResult || undefined,
              page: auditPage,
              page_size: 25,
            })
            .then((res) => {
              setAuditPaged(res);
              setAuditLogs(res.items);
            })
        );
      }
      if (canAlerts) {
        tasks.push(api.getPlatformAlerts().then(setAlertsData));
        tasks.push(api.getPlatformIncidents().then(setIncidents));
        tasks.push(api.getPlatformNotifications().then(setNotifications));
        tasks.push(api.getPlatformNotificationSettings().then(setNotifSettings));
        if (incidentId) {
          const parsedId = Number(incidentId);
          if (Number.isInteger(parsedId) && parsedId > 0) {
            tasks.push(
              api
                .getPlatformIncidentDetail(parsedId)
                .then(setSelectedIncident)
                .catch((err: any) => {
                  setSelectedIncident(null);
                  setError(err?.message || `Unable to load incident INC-${incidentId}.`);
                })
            );
          } else {
            setSelectedIncident(null);
            setError('Invalid incident ID in URL.');
          }
        }
      }
      if (isOwner) {
        tasks.push(api.getPlatformAlertRules().then(setAlertRules));
      }
      if (canPlatformUsers) {
        tasks.push(api.getPlatformUsers().then(setPlatformUsers));
        tasks.push(api.getPlatformPermissionCatalog().then(setPermCatalog));
      }
      if (canCompanies) {
        tasks.push(api.getPlatformUsage().then(setUsage));
        tasks.push(api.getPlatformSaasOverview().then(setSaasOverview));
        tasks.push(api.getPlatformCompanyMetadata().then(setCompanies));
        tasks.push(
          api
            .getPlatformCompanyDirectory({
              search: compSearch || undefined,
              status: (compStatusFilter as any) || undefined,
              date_from: compDateFrom || undefined,
              date_to: compDateTo || undefined,
              page: compPage,
              page_size: 15,
            })
            .then(setCompanyDir)
        );
        if (companyCode) {
          tasks.push(
            api
              .getPlatformCompanyByCode(companyCode)
              .then((item) => {
                setDeepLinkedCompany(item);
                setDeepLinkError(null);
              })
              .catch((err: any) => {
                setDeepLinkedCompany(null);
                setDeepLinkError(err?.message || `Unable to load company ${companyCode}.`);
              })
          );
        } else {
          setDeepLinkedCompany(null);
          setDeepLinkError(null);
        }
      }
      await Promise.all(tasks);
    } catch (err: any) {
      setError(err.message || 'Failed to load platform telemetry.');
    } finally {
      setIsLoading(false);
    }
  }, [
    canHealth,
    canLogs,
    canAudit,
    canAlerts,
    isOwner,
    canPlatformUsers,
    canCompanies,
    companyCode,
    incidentId,
    perfRange,
    compSearch,
    compStatusFilter,
    compDateFrom,
    compDateTo,
    compPage,
    auditSearchActor,
    auditSearchAction,
    auditSearchResult,
    auditPage,
  ]);

  useEffect(() => {
    if (companyCode) {
      setActiveSection('companies');
    } else if (isAlertsDeepLink) {
      setActiveSection('alerts');
    }
  }, [companyCode, isAlertsDeepLink]);

  useEffect(() => {
    loadSectionData();
  }, [loadSectionData]);

  const formatMetric = (val: number | string | null | undefined, suffix = '') => {
    if (val === null || val === undefined) return 'Not available';
    return `${val}${suffix}`;
  };

  const formatUptime = (seconds: number | null | undefined) => {
    if (seconds === null || seconds === undefined) return 'Not available';
    const hrs = Math.floor(seconds / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    const secs = Math.floor(seconds % 60);
    return `${hrs}h ${mins}m ${secs}s`;
  };

  useEffect(() => {
    if (!isMobileDrawerOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setIsMobileDrawerOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isMobileDrawerOpen]);

  return (
    <div className="min-h-screen bg-[#FFF9F6] text-[#30232A] flex flex-col overflow-x-clip">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 bg-white/95 backdrop-blur-md border-b border-[#F0E1E1]">
        <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 py-3 flex items-center justify-between gap-2 sm:gap-4">
          <div className="flex items-center gap-2.5 sm:gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setIsMobileDrawerOpen(true)}
              aria-label="Open Dev Console navigation"
              aria-expanded={isMobileDrawerOpen}
              aria-controls="devconsole-mobile-drawer"
              className="md:hidden p-2 -ml-1 rounded-xl text-[#30232A] hover:text-[#A20D38] hover:bg-[#FCEDEC] touch-target flex items-center justify-center shrink-0"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="w-9 h-9 sm:w-10 sm:h-10 rounded-xl bg-[#FCEDEC] text-[#A20D38] flex items-center justify-center shrink-0">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="font-serif text-base sm:text-lg font-bold text-[#30232A] truncate">BandhSetu Dev Console</h1>
                <Badge variant={platformUser?.role === 'PLATFORM_OWNER' ? 'danger' : 'info'}>
                  {platformUser?.role}
                </Badge>
              </div>
              {(() => {
                const mailto = formatMailtoHref(platformUser?.email);
                return mailto ? (
                  <a href={mailto} className="text-xs text-[#786773] hover:text-[#A20D38] hover:underline truncate block">
                    {platformUser?.email}
                  </a>
                ) : (
                  <p className="text-xs text-[#786773] truncate">{platformUser?.email}</p>
                );
              })()}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <Button
              variant="outline"
              size="sm"
              isLoading={isLoading}
              onClick={loadSectionData}
              icon={<RefreshCw className="w-3.5 h-3.5" />}
            >
              <span className="hidden sm:inline">Refresh</span>
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={logoutPlatform}
              icon={<LogOut className="w-3.5 h-3.5" />}
            >
              <span className="hidden sm:inline">Sign Out</span>
            </Button>
          </div>
        </div>
      </header>

      {/* Mobile Navigation Drawer for DevConsole */}
      {isMobileDrawerOpen && (
        <div
          id="devconsole-mobile-drawer"
          role="dialog"
          aria-modal="true"
          aria-label="Dev Console Navigation"
          className="md:hidden fixed inset-0 z-50 flex animate-fade-in"
        >
          <div
            className="fixed inset-0 bg-black/50 backdrop-blur-xs"
            onClick={() => setIsMobileDrawerOpen(false)}
          />
          <div className="relative z-10 w-72 max-w-[85vw] h-full bg-[#FFF9F6] border-r border-[#F0E1E1] shadow-2xl p-4 overflow-y-auto flex flex-col gap-2">
            <div className="flex items-center justify-between pb-3 border-b border-[#F0E1E1] mb-1">
              <span className="font-serif font-bold text-sm text-[#30232A]">Dev Console Menu</span>
              <button
                type="button"
                onClick={() => setIsMobileDrawerOpen(false)}
                aria-label="Close Dev Console navigation"
                className="p-2 rounded-full text-[#786773] hover:text-[#A20D38] hover:bg-[#FCEDEC]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            {navItems.map((item) => {
              const isActive = activeSection === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => {
                    setActiveSection(item.id);
                    setIsMobileDrawerOpen(false);
                  }}
                  className={`flex items-center gap-2.5 px-3.5 py-3 rounded-xl text-xs font-semibold transition-all cursor-pointer touch-target ${
                    isActive
                      ? 'bg-[#A20D38] text-white shadow-xs'
                      : 'bg-white text-[#30232A] border border-[#F0E1E1] hover:bg-[#FCEDEC]/50'
                  }`}
                >
                  {item.icon}
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div className="max-w-7xl w-full mx-auto px-3 sm:px-6 lg:px-8 py-5 sm:py-6 flex-1 flex flex-col md:flex-row gap-6">
        {/* Desktop Sidebar Navigation */}
        <aside className="hidden md:block md:w-60 shrink-0">
          <div className="flex flex-col gap-1.5">
            {navItems.map((item) => {
              const isActive = activeSection === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setActiveSection(item.id)}
                  className={`flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl text-xs font-semibold whitespace-nowrap transition-all cursor-pointer ${
                    isActive
                      ? 'bg-[#A20D38] text-white shadow-xs'
                      : 'bg-white text-[#30232A] border border-[#F0E1E1] hover:bg-[#FCEDEC]/50'
                  }`}
                >
                  {item.icon}
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        </aside>

        {/* Main Content */}
        <main className="flex-1 min-w-0 space-y-6">
          {error && (
            <div className="p-4 rounded-2xl bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center gap-2.5">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {isLoading && !overview ? (
            <div className="py-16 flex justify-center">
              <LoadingSpinner />
            </div>
          ) : (
            <>
              {/* 1. OVERVIEW */}
              {activeSection === 'overview' && overview && (
                <div className="space-y-6">
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">System Status</p>
                      <p className="text-2xl font-serif font-bold text-[#30232A] mt-1">{overview.system_status}</p>
                      <p className="text-[11px] text-[#786773] mt-1">{overview.timestamp_ist}</p>
                    </Card>
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">API Availability</p>
                      <p className="text-2xl font-serif font-bold text-[#30232A] mt-1">
                        {formatMetric(overview.api_availability_pct, '%')}
                      </p>
                    </Card>
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">Avg Response Time</p>
                      <p className="text-2xl font-serif font-bold text-[#30232A] mt-1">
                        {formatMetric(overview.avg_response_time_ms, ' ms')}
                      </p>
                    </Card>
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">Error Count (5xx)</p>
                      <p className="text-2xl font-serif font-bold text-[#A20D38] mt-1">{overview.error_count}</p>
                    </Card>
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">Active Platform Users</p>
                      <p className="text-2xl font-serif font-bold text-[#30232A] mt-1">{overview.active_platform_users}</p>
                    </Card>
                    <Card>
                      <p className="text-xs font-semibold text-[#786773] uppercase">Active Companies</p>
                      <p className="text-2xl font-serif font-bold text-[#30232A] mt-1">{overview.active_companies}</p>
                    </Card>
                  </div>

                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Recent Critical Alerts</h2>
                    {overview.recent_critical_alerts.length === 0 ? (
                      <EmptyState title="No Critical Alerts" description="All monitored platform services are operating normally." />
                    ) : (
                      <div className="space-y-2">
                        {overview.recent_critical_alerts.map((al, i) => (
                          <div key={i} className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs flex items-center justify-between gap-2">
                            <span className="font-semibold text-rose-900">[{al.severity}] {al.title}</span>
                            <span className="text-rose-700 font-mono">{al.timestamp_ist}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </Card>

                  {saasOverview && (
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">SaaS Platform Growth & Accounts</h2>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Total Companies</p>
                          <p className="text-lg font-bold text-[#30232A] mt-0.5">{saasOverview.total_companies}</p>
                          <p className="text-[11px] text-[#786773]">
                            Active: {saasOverview.active_companies} • Suspended: {saasOverview.suspended_companies}
                          </p>
                        </div>
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Registered Users</p>
                          <p className="text-lg font-bold text-[#30232A] mt-0.5">{saasOverview.total_registered_users}</p>
                          <p className="text-[11px] text-[#786773]">All tenant accounts</p>
                        </div>
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Recently Active</p>
                          <p className="text-lg font-bold text-[#30232A] mt-0.5">
                            {saasOverview.daily_active_users_24h} / {saasOverview.weekly_active_users_7d}
                          </p>
                          <p className="text-[11px] text-[#786773]">24h DAU / 7d WAU (30d: {saasOverview.monthly_active_users_30d})</p>
                        </div>
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Subscriptions</p>
                          <p className="text-sm font-bold text-[#30232A] mt-1">Not available</p>
                          <p className="text-[11px] text-[#786773]">{saasOverview.subscription_note}</p>
                        </div>
                      </div>
                    </Card>
                  )}
                </div>
              )}

              {/* 2. SYSTEM HEALTH */}
              {activeSection === 'health' && canHealth && (
                <div className="space-y-6">
                  {!health ? (
                    <EmptyState title="System Health Unavailable" description="Health telemetry could not be loaded." />
                  ) : (
                    <>
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Backend Status</p>
                          <p className="text-xl font-bold text-emerald-700 mt-1">{health.backend_status}</p>
                        </Card>
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Database Connectivity</p>
                          <p className={`text-xl font-bold mt-1 ${health.database_connected ? 'text-emerald-700' : 'text-rose-700'}`}>
                            {health.database_connected ? 'Connected' : 'Disconnected'}
                          </p>
                        </Card>
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Database Latency</p>
                          <p className="text-xl font-bold text-[#30232A] mt-1">{formatMetric(health.database_latency_ms, ' ms')}</p>
                        </Card>
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Server Uptime</p>
                          <p className="text-xl font-bold text-[#30232A] mt-1">{formatUptime(health.server_uptime_seconds)}</p>
                        </Card>
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Last Health Check</p>
                          <p className="text-sm font-semibold text-[#30232A] mt-1">
                            {health.last_successful_health_check_ist || 'Not available'}
                          </p>
                        </Card>
                        <Card>
                          <p className="text-xs text-[#786773] uppercase font-semibold">Backup Status</p>
                          <p className="text-sm font-semibold text-[#30232A] mt-1">{health.backup_status || 'Not available'}</p>
                        </Card>
                      </div>

                      <Card>
                        <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Uptime & Check History</h2>
                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 text-xs mb-3">
                          <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                            <p className="text-[#786773] uppercase font-semibold">Internal Checks (24h)</p>
                            <p className="text-lg font-bold text-[#30232A] mt-1">
                              {health.internal_checks_last_24h?.internal_availability_pct !== null &&
                              health.internal_checks_last_24h?.internal_availability_pct !== undefined
                                ? `${health.internal_checks_last_24h.internal_availability_pct}%`
                                : 'Not available'}
                            </p>
                            <p className="text-[11px] text-[#786773] mt-0.5">
                              {health.internal_checks_last_24h
                                ? `${health.internal_checks_last_24h.healthy} ok / ${health.internal_checks_last_24h.failed} failed`
                                : 'No checks recorded'}
                            </p>
                          </div>
                          <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] sm:col-span-2">
                            <p className="text-[#786773] uppercase font-semibold">External Uptime Monitor</p>
                            <p className="text-sm font-bold text-[#30232A] mt-1">
                              {health.external_monitor_configured ? 'Connected' : 'Not Integrated'}
                            </p>
                            <p className="text-[11px] text-[#786773] mt-0.5">
                              {health.monitoring_note || 'Internal self-monitoring only; configure an external probe on GET /api/v1/health.'}
                            </p>
                          </div>
                        </div>
                      </Card>

                      <Card>
                        <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Recent Service Incidents</h2>
                        {health.recent_incidents.length === 0 ? (
                          <EmptyState title="No Service Incidents" description="No recent backend or database incidents recorded." />
                        ) : (
                          <div className="space-y-2">
                            {health.recent_incidents.map((inc, idx) => (
                              <div key={idx} className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs flex justify-between gap-2">
                                <div>
                                  <span className="font-bold text-amber-900">[{inc.severity}] {inc.service}: </span>
                                  <span className="text-amber-800">{inc.message}</span>
                                </div>
                                <span className="text-amber-700 font-mono shrink-0">{inc.timestamp_ist}</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </Card>
                    </>
                  )}
                </div>
              )}

              {/* 3. API PERFORMANCE */}
              {activeSection === 'performance' && canHealth && performance && (
                <div className="space-y-6">
                  <div className="flex items-center justify-between flex-wrap gap-2">
                    <h2 className="font-serif text-base font-bold text-[#30232A]">Historical API Performance</h2>
                    <div className="flex gap-1.5">
                      {(['1h', '24h', '7d', '30d'] as const).map((r) => (
                        <button
                          key={r}
                          onClick={() => setPerfRange(r)}
                          className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                            perfRange === r
                              ? 'bg-[#6F163D] text-white'
                              : 'bg-white border border-[#F0E1E1] text-[#30232A] hover:bg-[#FFF9F6]'
                          }`}
                        >
                          {r === '1h' ? 'Last 1h' : r === '24h' ? 'Last 24h' : r === '7d' ? 'Last 7d' : 'Last 30d'}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Total Request Count</p>
                      <p className="text-2xl font-serif font-bold mt-1">{performance.request_count}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Average Response Time</p>
                      <p className="text-2xl font-serif font-bold mt-1">{formatMetric(performance.avg_response_time_ms, ' ms')}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">p95 Response Time</p>
                      <p className="text-2xl font-serif font-bold mt-1">{formatMetric(performance.p95_response_time_ms, ' ms')}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">5xx Error Rate</p>
                      <p className="text-2xl font-serif font-bold mt-1">{formatMetric(performance.error_rate_pct, '%')}</p>
                      <p className="text-[11px] text-[#786773] mt-0.5">
                        4xx: {performance.total_4xx ?? 0} • 5xx: {performance.total_5xx ?? 0}
                      </p>
                    </Card>
                  </div>

                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Historical Request Volume & Latency (5-min Buckets)</h2>
                    {!performance.time_series || performance.time_series.length === 0 ? (
                      <EmptyState title="Not available" description="No persisted time-bucketed telemetry in the selected range yet." />
                    ) : (
                      <div className="overflow-x-auto max-h-72">
                        <table className="w-full text-xs text-left">
                          <thead>
                            <tr className="border-b border-[#F0E1E1] text-[#786773]">
                              <th className="py-2 pr-4">Bucket (IST)</th>
                              <th className="py-2 pr-4">Requests</th>
                              <th className="py-2 pr-4">Avg Latency (ms)</th>
                              <th className="py-2 pr-4">4xx</th>
                              <th className="py-2">5xx</th>
                            </tr>
                          </thead>
                          <tbody>
                            {performance.time_series.slice(-24).map((b, idx) => (
                              <tr key={idx} className="border-b border-slate-100">
                                <td className="py-2 pr-4 font-mono">{b.bucket_start_ist}</td>
                                <td className="py-2 pr-4 font-semibold">{b.request_count}</td>
                                <td className="py-2 pr-4">{b.avg_latency_ms}</td>
                                <td className="py-2 pr-4">{b.errors_4xx}</td>
                                <td className="py-2">{b.errors_5xx}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </Card>

                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">HTTP Status Code Distribution</h2>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                      {Object.entries(performance.status_distribution).map(([code, count]) => (
                        <div key={code} className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] text-center">
                          <p className="text-xs font-mono font-bold text-[#786773]">{code}</p>
                          <p className="text-xl font-bold text-[#30232A] mt-1">{count}</p>
                        </div>
                      ))}
                    </div>
                  </Card>

                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Slow Endpoints (Avg ≥ 50ms or Max ≥ 100ms)</h2>
                    {performance.slow_endpoints.length === 0 ? (
                      <EmptyState title="No Slow Endpoints" description="All observed endpoints are responding within threshold." />
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs text-left">
                          <thead>
                            <tr className="border-b border-[#F0E1E1] text-[#786773]">
                              <th className="py-2 pr-4">Endpoint</th>
                              <th className="py-2 pr-4">Requests</th>
                              <th className="py-2 pr-4">Avg (ms)</th>
                              <th className="py-2 pr-4">Max (ms)</th>
                              <th className="py-2">Errors</th>
                            </tr>
                          </thead>
                          <tbody>
                            {performance.slow_endpoints.map((ep) => (
                              <tr key={ep.endpoint} className="border-b border-slate-100">
                                <td className="py-2 pr-4 font-mono font-semibold">{ep.endpoint}</td>
                                <td className="py-2 pr-4">{ep.request_count}</td>
                                <td className="py-2 pr-4">{ep.avg_ms}</td>
                                <td className="py-2 pr-4">{ep.max_ms}</td>
                                <td className="py-2">{ep.error_count}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </Card>
                </div>
              )}

              {/* 4. ERROR MONITORING & ALERTS */}
              {activeSection === 'errors' && canLogs && errorsData && (
                <div className="space-y-6">
                  <Card>
                    <div className="flex items-center justify-between mb-4">
                      <h2 className="font-serif text-base font-bold text-[#30232A]">Grouped Application Errors (Redacted)</h2>
                      <div className="flex gap-2 text-xs">
                        <Badge variant="danger">5xx: {errorsData.total_5xx}</Badge>
                        <Badge variant="warning">4xx: {errorsData.total_4xx}</Badge>
                      </div>
                    </div>
                    {errorsData.errors.length === 0 ? (
                      <EmptyState title="No Application Errors" description="Zero unhandled or 5xx errors recorded." />
                    ) : (
                      <div className="space-y-2.5">
                        {errorsData.errors.map((err, i) => (
                          <div key={err.fingerprint || `${err.request_id}-${i}`} className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] text-xs space-y-1">
                            <div className="flex items-center justify-between gap-2 flex-wrap">
                              <span className="font-bold text-[#A20D38]">
                                [{err.severity}] {err.endpoint} ({err.status_code})
                                {err.occurrence_count && err.occurrence_count > 1 ? ` × ${err.occurrence_count}` : ''}
                              </span>
                              <span className="font-mono text-[#786773]">
                                Trace: {err.trace_id || err.request_id} • {err.last_seen_ist || err.timestamp_ist}
                              </span>
                            </div>
                            <p className="text-[#30232A]">{err.summary}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </Card>

                  {alertsData && (
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Operational Alerts (Active & Resolved)</h2>
                      {alertsData.active_alerts.length === 0 && alertsData.resolved_alerts.length === 0 ? (
                        <EmptyState title="No Operational Alerts" description="No threshold alerts have been triggered." />
                      ) : (
                        <div className="space-y-2.5 text-xs">
                          {alertsData.active_alerts.map((al) => (
                            <div key={al.id} className="p-3 rounded-xl bg-rose-50 border border-rose-200 flex items-start justify-between gap-2">
                              <div>
                                <p className="font-bold text-rose-900">[{al.severity}] {al.title} (Active)</p>
                                <p className="text-rose-800 mt-0.5">{al.message}</p>
                              </div>
                              <span className="font-mono text-rose-700 shrink-0">{al.last_seen_at_ist}</span>
                            </div>
                          ))}
                          {alertsData.resolved_alerts.map((al) => (
                            <div key={al.id} className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 flex items-start justify-between gap-2">
                              <div>
                                <p className="font-bold text-emerald-900">[{al.severity}] {al.title} (Resolved)</p>
                                <p className="text-emerald-800 mt-0.5">{al.message}</p>
                              </div>
                              <span className="font-mono text-emerald-700 shrink-0">{al.resolved_at_ist || al.last_seen_at_ist}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>
                  )}
                </div>
              )}

              {/* 5. USAGE ANALYTICS */}
              {activeSection === 'usage' && canCompanies && usage && (
                <div className="space-y-6">
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Daily Active Users</p>
                      <p className="text-2xl font-serif font-bold mt-1">{usage.daily_active_users}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Weekly Active Users</p>
                      <p className="text-2xl font-serif font-bold mt-1">{usage.weekly_active_users}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Monthly Active Users</p>
                      <p className="text-2xl font-serif font-bold mt-1">{usage.monthly_active_users}</p>
                    </Card>
                    <Card>
                      <p className="text-xs text-[#786773] uppercase font-semibold">Active Companies</p>
                      <p className="text-2xl font-serif font-bold mt-1">{usage.active_companies}</p>
                    </Card>
                  </div>

                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Most-Used Features</h2>
                      {usage.most_used_features.length === 0 ? (
                        <EmptyState title="No Traffic Yet" description="Feature usage appears as API requests are processed." />
                      ) : (
                        <div className="space-y-2 text-xs">
                          {usage.most_used_features.map((f) => (
                            <div key={f.endpoint} className="flex justify-between p-2.5 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <span className="font-mono truncate pr-2">{f.endpoint}</span>
                              <span className="font-bold shrink-0">{f.request_count} reqs</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>

                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Peak Usage Periods</h2>
                      {usage.peak_usage_periods.length === 0 ? (
                        <EmptyState title="Not Available" description="No peak period data recorded yet." />
                      ) : (
                        <div className="space-y-2 text-xs">
                          {usage.peak_usage_periods.map((p) => (
                            <div key={p.period} className="flex justify-between p-2.5 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <span className="font-semibold">{p.period}</span>
                              <span className="font-bold">{p.requests} requests</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>
                  </div>
                </div>
              )}

              {/* 6. COMPANY DIRECTORY */}
              {activeSection === 'companies' && !canCompanies && companyCode && (
                <Card className="border-rose-200 bg-rose-50/60">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h2 className="font-serif text-base font-bold text-rose-900">Access Restricted</h2>
                      <p className="text-xs text-rose-700 mt-1">
                        Your platform account lacks the <code className="font-mono">companies:metadata</code> permission required to review {companyCode}.
                      </p>
                    </div>
                    <Button size="sm" variant="outline" onClick={() => navigate('/dev-console')}>
                      Back to Overview
                    </Button>
                  </div>
                </Card>
              )}

              {activeSection === 'companies' && canCompanies && (
                <div className="space-y-4">
                  {/* Deep-linked Company Registration Review Screen */}
                  {companyCode && (
                    <Card className="border-[#A50D3D]/30 bg-white">
                      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-[#F0E1E1]">
                        <div>
                          <p className="text-[11px] font-bold uppercase tracking-wider text-[#A50D3D]">
                            Company Registration Review
                          </p>
                          <h2 className="font-serif text-lg font-bold text-[#30232A]">
                            {deepLinkedCompany ? `${deepLinkedCompany.name} (${deepLinkedCompany.code})` : companyCode}
                          </h2>
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          icon={<ArrowLeft className="w-3.5 h-3.5" />}
                          onClick={() => navigate('/dev-console')}
                        >
                          All Companies
                        </Button>
                      </div>

                      {deepLinkError && (
                        <div className="mt-3 p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-center gap-2">
                          <AlertCircle className="w-4 h-4 shrink-0" />
                          <span>{deepLinkError}</span>
                        </div>
                      )}

                      {deepLinkedCompany && (
                        <div className="mt-4 space-y-4">
                          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Company Name</p>
                              <p className="font-bold text-[#30232A] mt-0.5">{deepLinkedCompany.name}</p>
                            </div>
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Company ID</p>
                              <p className="font-bold font-mono text-[#A50D3D] mt-0.5">{deepLinkedCompany.code}</p>
                            </div>
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Registration Status</p>
                              <div className="mt-1">
                                <Badge
                                  variant={
                                    deepLinkedCompany.status === 'PENDING_REVIEW'
                                      ? 'warning'
                                      : deepLinkedCompany.status === 'ACTIVE' || deepLinkedCompany.status === 'Active'
                                        ? 'success'
                                        : 'danger'
                                  }
                                >
                                  {deepLinkedCompany.status}
                                </Badge>
                              </div>
                            </div>
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Registration Date</p>
                              <p className="font-semibold text-[#30232A] mt-0.5">
                                {new Date(deepLinkedCompany.created_at).toLocaleString()}
                              </p>
                            </div>
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Total Managers</p>
                              <p className="font-bold text-[#30232A] mt-0.5">{deepLinkedCompany.manager_count ?? 0}</p>
                            </div>
                            <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                              <p className="text-[#786773] font-semibold uppercase text-[10px]">Total Artisans</p>
                              <p className="font-bold text-[#30232A] mt-0.5">{deepLinkedCompany.artisan_count ?? 0}</p>
                            </div>
                            {isOwner && deepLinkedCompany.owner_email && (
                              <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] sm:col-span-2 lg:col-span-3">
                                <p className="text-[#786773] font-semibold uppercase text-[10px]">Company Owner (Owner-Only View)</p>
                                <p className="font-semibold text-[#30232A] mt-0.5">
                                  {deepLinkedCompany.owner_name || 'Primary Admin'} ({deepLinkedCompany.owner_email})
                                </p>
                              </div>
                            )}
                          </div>

                          {canApproveCompanies && deepLinkedCompany.status === 'PENDING_REVIEW' && (
                            <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[#F0E1E1]">
                              <Button
                                size="sm"
                                onClick={() => {
                                  setCompModal({ company: deepLinkedCompany, action: 'approve' });
                                  setCompReason('');
                                  setCompPassword('');
                                }}
                              >
                                Approve Company
                              </Button>
                              <Button
                                size="sm"
                                variant="danger"
                                onClick={() => {
                                  setCompModal({ company: deepLinkedCompany, action: 'reject' });
                                  setCompReason('');
                                  setCompPassword('');
                                }}
                              >
                                Reject Company
                              </Button>
                            </div>
                          )}
                        </div>
                      )}
                    </Card>
                  )}

                  {/* Pending Review Companies Section */}
                  {companyDir && companyDir.items.some((c) => c.status === 'PENDING_REVIEW') && (
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Pending Company Approvals</h2>
                      <div className="space-y-2.5 text-xs">
                        {companyDir.items
                          .filter((c) => c.status === 'PENDING_REVIEW')
                          .map((c) => (
                            <div key={c.id} className="p-3 rounded-xl bg-amber-50 border border-amber-200 flex flex-wrap items-center justify-between gap-3">
                              <div>
                                <p className="font-bold text-amber-900">
                                  {c.name} ({c.code}) — PENDING REVIEW
                                </p>
                                <p className="text-amber-800">
                                  {isOwner && c.owner_email ? `Owner: ${c.owner_name || 'Primary Admin'} (${c.owner_email}) • ` : ''}
                                  Managers: {c.manager_count ?? 0} • Artisans: {c.artisan_count ?? 0} • Registered: {new Date(c.created_at).toLocaleString()}
                                </p>
                              </div>
                              {canApproveCompanies && (
                                <div className="flex gap-2">
                                  <Button
                                    size="sm"
                                    onClick={() => {
                                      setCompModal({ company: c, action: 'approve' });
                                      setCompReason('');
                                      setCompPassword('');
                                    }}
                                  >
                                    Approve
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => {
                                      setCompModal({ company: c, action: 'reject' });
                                      setCompReason('');
                                      setCompPassword('');
                                    }}
                                  >
                                    Reject
                                  </Button>
                                </div>
                              )}
                            </div>
                          ))}
                      </div>
                    </Card>
                  )}

                  <Card>
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
                      <h2 className="font-serif text-base font-bold text-[#30232A]">Company Directory (Non-Operational Metadata)</h2>
                      <div className="flex flex-wrap gap-2">
                        <input
                          type="text"
                          placeholder="Search name, code, email..."
                          value={compSearch}
                          onChange={(e) => {
                            setCompSearch(e.target.value);
                            setCompPage(1);
                          }}
                          className="px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <select
                          value={compStatusFilter}
                          onChange={(e) => {
                            setCompStatusFilter(e.target.value);
                            setCompPage(1);
                          }}
                          className="px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs bg-white"
                        >
                          <option value="">All Statuses</option>
                          <option value="PENDING_REVIEW">Pending Review</option>
                          <option value="ACTIVE">Active</option>
                          <option value="SUSPENDED">Suspended</option>
                          <option value="REJECTED">Rejected</option>
                        </select>
                        <input
                          type="date"
                          title="Registered From"
                          value={compDateFrom}
                          onChange={(e) => {
                            setCompDateFrom(e.target.value);
                            setCompPage(1);
                          }}
                          className="px-2.5 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <input
                          type="date"
                          title="Registered To"
                          value={compDateTo}
                          onChange={(e) => {
                            setCompDateTo(e.target.value);
                            setCompPage(1);
                          }}
                          className="px-2.5 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                      </div>
                    </div>

                    {(!companyDir || companyDir.items.length === 0) && companies.length === 0 ? (
                      <EmptyState title="No Companies Found" description="No registered companies match the current filter." />
                    ) : (
                      <>
                        <div className="overflow-x-auto">
                          <table className="w-full text-xs text-left">
                            <thead>
                              <tr className="border-b border-[#F0E1E1] text-[#786773]">
                                <th className="py-2 pr-4">Code</th>
                                <th className="py-2 pr-4">Company</th>
                                <th className="py-2 pr-4">Status</th>
                                <th className="py-2 pr-4">Managers</th>
                                <th className="py-2 pr-4">Artisans</th>
                                <th className="py-2 pr-4">Reason / Notes</th>
                                <th className="py-2 pr-4">Registered</th>
                                {(isOwner || canApproveCompanies) && <th className="py-2">Actions</th>}
                              </tr>
                            </thead>
                            <tbody>
                              {(companyDir ? companyDir.items : companies.map((c) => ({ ...c, manager_count: 0, artisan_count: 0, last_activity_at: null, suspension_reason: null, rejection_reason: null, owner_name: null, owner_email: null }))).map((c) => {
                                const stUp = (c.status || '').toUpperCase();
                                const badgeVariant =
                                  stUp === 'ACTIVE' ? 'success' : stUp === 'PENDING_REVIEW' ? 'warning' : 'danger';
                                return (
                                  <tr key={c.id} className="border-b border-slate-100">
                                    <td className="py-2.5 pr-4 font-mono font-bold text-[#A20D38]">{c.code}</td>
                                    <td className="py-2.5 pr-4">
                                      <p className="font-semibold">{c.name}</p>
                                      {isOwner && c.owner_email && (
                                        <p className="text-[11px] text-[#786773]">
                                          {c.owner_name || 'Owner'} ({c.owner_email})
                                        </p>
                                      )}
                                    </td>
                                    <td className="py-2.5 pr-4">
                                      <Badge variant={badgeVariant}>{c.status}</Badge>
                                    </td>
                                    <td className="py-2.5 pr-4">{c.manager_count ?? 0}</td>
                                    <td className="py-2.5 pr-4">{c.artisan_count ?? 0}</td>
                                    <td className="py-2.5 pr-4 max-w-xs truncate text-[#786773]">
                                      {c.suspension_reason || c.rejection_reason || '—'}
                                    </td>
                                    <td className="py-2.5 pr-4 text-[#786773]">{new Date(c.created_at).toLocaleDateString()}</td>
                                    {(isOwner || canApproveCompanies) && (
                                      <td className="py-2.5 flex flex-wrap gap-1.5">
                                        {canApproveCompanies && (stUp === 'PENDING_REVIEW' || (isOwner && stUp === 'REJECTED')) && (
                                          <Button
                                            size="sm"
                                            onClick={() => {
                                              setCompModal({ company: c, action: 'approve' });
                                              setCompReason('');
                                              setCompPassword('');
                                            }}
                                          >
                                            Approve
                                          </Button>
                                        )}
                                        {canApproveCompanies && stUp === 'PENDING_REVIEW' && (
                                          <Button
                                            size="sm"
                                            variant="secondary"
                                            onClick={() => {
                                              setCompModal({ company: c, action: 'reject' });
                                              setCompReason('');
                                              setCompPassword('');
                                            }}
                                          >
                                            Reject
                                          </Button>
                                        )}
                                        {isOwner && stUp === 'ACTIVE' && (
                                          <Button
                                            size="sm"
                                            variant="secondary"
                                            onClick={() => {
                                              setCompModal({ company: c, action: 'suspend' });
                                              setCompReason('');
                                              setCompPassword('');
                                            }}
                                          >
                                            Suspend
                                          </Button>
                                        )}
                                        {isOwner && stUp === 'SUSPENDED' && (
                                          <Button
                                            size="sm"
                                            onClick={() => {
                                              setCompModal({ company: c, action: 'reactivate' });
                                              setCompReason('');
                                              setCompPassword('');
                                            }}
                                          >
                                            Reactivate
                                          </Button>
                                        )}
                                      </td>
                                    )}
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                        {companyDir && companyDir.total_pages > 1 && (
                          <div className="flex items-center justify-between mt-4 text-xs text-[#786773]">
                            <span>Page {companyDir.page} of {companyDir.total_pages} ({companyDir.total} companies)</span>
                            <div className="flex gap-2">
                              <Button size="sm" variant="secondary" disabled={!companyDir.has_prev} onClick={() => setCompPage((p) => Math.max(1, p - 1))}>Prev</Button>
                              <Button size="sm" variant="secondary" disabled={!companyDir.has_next} onClick={() => setCompPage((p) => p + 1)}>Next</Button>
                            </div>
                          </div>
                        )}
                      </>
                    )}
                  </Card>

                  {compModal && (isOwner || canApproveCompanies) && (
                    <Card>
                      <h3 className="font-serif text-sm font-bold text-[#30232A] mb-2">
                        {compModal.action === 'approve'
                          ? 'Approve Company'
                          : compModal.action === 'reject'
                          ? 'Reject Registration'
                          : compModal.action === 'suspend'
                          ? 'Suspend / Restrict Company'
                          : 'Reactivate Company'}
                        : {compModal.company.name} ({compModal.company.code})
                      </h3>
                      <p className="text-xs text-[#786773] mb-3">
                        {compModal.action === 'suspend'
                          ? 'Suspending revokes existing tenant sessions and blocks logins while preserving 100% of company data and audit logs.'
                          : compModal.action === 'reject'
                          ? 'Rejecting blocks tenant access and records the rejection reason in immutable platform audit logs.'
                          : 'Confirming activates tenant access without altering company records.'}
                      </p>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-3">
                        <input
                          type="text"
                          placeholder={compModal.action === 'approve' ? 'Approval note (optional)...' : 'Reason (min 5 characters)...'}
                          value={compReason}
                          onChange={(e) => setCompReason(e.target.value)}
                          className="px-3 py-2 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <input
                          type="password"
                          placeholder="Confirm your password..."
                          value={compPassword}
                          onChange={(e) => setCompPassword(e.target.value)}
                          className="px-3 py-2 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                      </div>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          onClick={async () => {
                            try {
                              if (compModal.action === 'approve') {
                                await api.approvePlatformCompany(compModal.company.id, compPassword, compReason || undefined);
                              } else if (compModal.action === 'reject') {
                                await api.rejectPlatformCompany(compModal.company.id, compReason, compPassword);
                              } else if (compModal.action === 'suspend') {
                                await api.suspendPlatformCompany(compModal.company.id, compReason, compPassword);
                              } else {
                                await api.reactivatePlatformCompany(compModal.company.id, compReason, compPassword);
                              }
                              setCompModal(null);
                              await loadSectionData();
                            } catch (e: any) {
                              setError(e.message);
                            }
                          }}
                        >
                          Confirm {compModal.action.toUpperCase()}
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => setCompModal(null)}>Cancel</Button>
                      </div>
                    </Card>
                  )}
                </div>
              )}

              {/* 6B. PLATFORM USERS & PERMISSIONS */}
              {activeSection === 'platform_users' && canPlatformUsers && (
                <div className="space-y-6">
                  {isOwner && (
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Invite Platform Developer</h2>
                      <p className="text-xs text-[#786773] mb-3">New developers start with zero permissions until explicitly granted.</p>
                      <div className="flex flex-wrap gap-2">
                        <input
                          type="text"
                          placeholder="Full name"
                          value={inviteName}
                          onChange={(e) => setInviteName(e.target.value)}
                          className="px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <input
                          type="email"
                          placeholder="Developer email"
                          value={inviteEmail}
                          onChange={(e) => setInviteEmail(e.target.value)}
                          className="px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <Button
                          size="sm"
                          onClick={async () => {
                            if (!inviteEmail.trim() || !inviteName.trim()) return;
                            try {
                              await api.createPlatformInvitation({
                                email: inviteEmail.trim(),
                                full_name: inviteName.trim(),
                                role: 'PLATFORM_DEVELOPER',
                                permissions: [],
                              });
                              setInviteEmail('');
                              setInviteName('');
                              setActionMsg('Platform developer invitation created (0 default permissions).');
                              await loadSectionData();
                            } catch (e: any) {
                              setError(e.message);
                            }
                          }}
                        >
                          Send Invitation
                        </Button>
                      </div>
                    </Card>
                  )}

                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Platform Users</h2>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs text-left">
                        <thead>
                          <tr className="border-b border-[#F0E1E1] text-[#786773]">
                            <th className="py-2 pr-4">User</th>
                            <th className="py-2 pr-4">Role</th>
                            <th className="py-2 pr-4">Status</th>
                            <th className="py-2 pr-4">Permissions</th>
                            <th className="py-2 pr-4">Last Login</th>
                            <th className="py-2">Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {platformUsers.map((u) => (
                            <tr key={u.id} className="border-b border-slate-100">
                              <td className="py-2.5 pr-4">
                                <p className="font-semibold">{u.full_name}</p>
                                <p className="text-[11px] text-[#786773]">{u.email}</p>
                              </td>
                              <td className="py-2.5 pr-4 font-mono">{u.role}</td>
                              <td className="py-2.5 pr-4">
                                <Badge variant={u.is_active && !u.is_locked ? 'success' : 'danger'}>
                                  {u.is_active && !u.is_locked ? 'Active' : 'Suspended'}
                                </Badge>
                              </td>
                              <td className="py-2.5 pr-4 max-w-xs truncate font-mono">
                                {u.role === 'PLATFORM_OWNER' ? '* (Full Owner)' : (u.permissions.length ? u.permissions.join(', ') : 'None')}
                              </td>
                              <td className="py-2.5 pr-4 text-[#786773]">
                                {u.last_login_at ? new Date(u.last_login_at).toLocaleString() : 'Never'}
                              </td>
                              <td className="py-2.5 flex flex-wrap gap-1.5">
                                {canManagePlatformPerms && u.role !== 'PLATFORM_OWNER' && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => {
                                      setPermEditUser(u);
                                      setPermEditDraft(u.permissions);
                                      setPermConfirmPwd('');
                                    }}
                                  >
                                    Permissions
                                  </Button>
                                )}
                                {canManagePlatformUsers && u.id !== platformUser?.id && u.role !== 'PLATFORM_OWNER' && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={async () => {
                                      try {
                                        await api.updatePlatformUser(u.id, { is_active: !u.is_active });
                                        await loadSectionData();
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    {u.is_active ? 'Suspend' : 'Reactivate'}
                                  </Button>
                                )}
                                {canRevokePlatformSessions && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={async () => {
                                      try {
                                        const sess = await api.getPlatformUserSessions(u.id);
                                        setSelectedUserSessions({ user: u, sessions: sess });
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    Sessions
                                  </Button>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </Card>

                  {permEditUser && canManagePlatformPerms && (
                    <Card>
                      <h3 className="font-serif text-sm font-bold text-[#30232A] mb-2">
                        Edit Developer Permissions: {permEditUser.full_name} ({permEditUser.email})
                      </h3>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs mb-3">
                        {permCatalog.map((item) => {
                          const checked = permEditDraft.includes(item.key);
                          return (
                            <label key={item.key} className="flex items-start gap-2 p-2 rounded-lg bg-[#FFF9F6] border border-[#F0E1E1] cursor-pointer">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => {
                                  setPermEditDraft((prev) =>
                                    prev.includes(item.key) ? prev.filter((k) => k !== item.key) : [...prev, item.key]
                                  );
                                }}
                              />
                              <div>
                                <p className="font-mono font-bold text-[#30232A]">{item.key}</p>
                                <p className="text-[11px] text-[#786773]">{item.description}</p>
                              </div>
                            </label>
                          );
                        })}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="password"
                          placeholder="Confirm your password to save..."
                          value={permConfirmPwd}
                          onChange={(e) => setPermConfirmPwd(e.target.value)}
                          className="px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                        />
                        <Button
                          size="sm"
                          onClick={async () => {
                            try {
                              await api.updatePlatformUser(permEditUser.id, {
                                permissions: permEditDraft,
                                confirm_password: permConfirmPwd,
                              });
                              setPermEditUser(null);
                              await loadSectionData();
                            } catch (e: any) {
                              setError(e.message);
                            }
                          }}
                        >
                          Save & Revoke Old Tokens
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => setPermEditUser(null)}>Cancel</Button>
                      </div>
                    </Card>
                  )}

                  {selectedUserSessions && (
                    <Card>
                      <div className="flex justify-between items-center mb-3">
                        <h3 className="font-serif text-sm font-bold text-[#30232A]">
                          Sessions for {selectedUserSessions.user.email}
                        </h3>
                        <Button size="sm" variant="secondary" onClick={() => setSelectedUserSessions(null)}>Close</Button>
                      </div>
                      <div className="space-y-2 text-xs">
                        {selectedUserSessions.sessions.map((s) => (
                          <div key={s.session_id} className="p-2.5 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] flex items-center justify-between gap-2">
                            <div>
                              <p className="font-mono font-bold">{s.session_id} • {s.ip_address || 'unknown'}</p>
                              <p className="text-[11px] text-[#786773]">
                                Status: {s.is_active ? 'Active' : `Revoked (${s.revoke_reason || 'n/a'})`} • Last activity: {new Date(s.last_activity_at).toLocaleString()}
                              </p>
                            </div>
                            {s.is_active && canRevokePlatformSessions && (
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={async () => {
                                  try {
                                    await api.revokePlatformSession(s.session_id);
                                    const updated = await api.getPlatformUserSessions(selectedUserSessions.user.id);
                                    setSelectedUserSessions({ user: selectedUserSessions.user, sessions: updated });
                                  } catch (e: any) {
                                    setError(e.message);
                                  }
                                }}
                              >
                                Revoke
                              </Button>
                            )}
                          </div>
                        ))}
                      </div>
                    </Card>
                  )}
                </div>
              )}

              {/* 7. PLATFORM AUDIT LOGS */}
              {activeSection === 'audit' && canAudit && (
                <Card>
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
                    <h2 className="font-serif text-base font-bold text-[#30232A]">Immutable Platform Audit Logs</h2>
                    <div className="flex flex-wrap gap-2">
                      <input
                        type="text"
                        placeholder="Filter actor..."
                        value={auditSearchActor}
                        onChange={(e) => {
                          setAuditSearchActor(e.target.value);
                          setAuditPage(1);
                        }}
                        className="px-2.5 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                      />
                      <input
                        type="text"
                        placeholder="Filter action..."
                        value={auditSearchAction}
                        onChange={(e) => {
                          setAuditSearchAction(e.target.value);
                          setAuditPage(1);
                        }}
                        className="px-2.5 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                      />
                      <select
                        value={auditSearchResult}
                        onChange={(e) => {
                          setAuditSearchResult(e.target.value as 'Success' | 'Blocked' | '');
                          setAuditPage(1);
                        }}
                        className="px-2.5 py-1.5 rounded-lg border border-[#F0E1E1] text-xs bg-white"
                      >
                        <option value="">All Results</option>
                        <option value="Success">Success</option>
                        <option value="Blocked">Blocked</option>
                      </select>
                    </div>
                  </div>
                  {auditLogs.length === 0 ? (
                    <EmptyState title="No Audit Logs" description="No platform-level audit events match the current filters." />
                  ) : (
                    <>
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs text-left">
                          <thead>
                            <tr className="border-b border-[#F0E1E1] text-[#786773]">
                              <th className="py-2 pr-4">Ref</th>
                              <th className="py-2 pr-4">Actor</th>
                              <th className="py-2 pr-4">Action</th>
                              <th className="py-2 pr-4">Target / Details</th>
                              <th className="py-2 pr-4">Result</th>
                              <th className="py-2">Timestamp (IST)</th>
                            </tr>
                          </thead>
                          <tbody>
                            {auditLogs.map((l) => (
                              <tr key={l.id} className="border-b border-slate-100">
                                <td className="py-2.5 pr-4 font-mono font-bold text-[#A20D38]">{l.audit_ref}</td>
                                <td className="py-2.5 pr-4">{l.actor} ({l.actor_role})</td>
                                <td className="py-2.5 pr-4 font-mono font-semibold">{l.action}</td>
                                <td className="py-2.5 pr-4 max-w-xs truncate">{l.target}</td>
                                <td className="py-2.5 pr-4">
                                  <Badge variant={l.result === 'Success' ? 'success' : 'danger'}>{l.result}</Badge>
                                </td>
                                <td className="py-2.5 text-[#786773] whitespace-nowrap">{l.timestamp_ist}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {auditPaged && auditPaged.total_pages > 1 && (
                        <div className="flex items-center justify-between mt-4 text-xs text-[#786773]">
                          <span>Page {auditPaged.page} of {auditPaged.total_pages} ({auditPaged.total} events)</span>
                          <div className="flex gap-2">
                            <Button size="sm" variant="secondary" disabled={!auditPaged.has_prev} onClick={() => setAuditPage((p) => Math.max(1, p - 1))}>Prev</Button>
                            <Button size="sm" variant="secondary" disabled={!auditPaged.has_next} onClick={() => setAuditPage((p) => p + 1)}>Next</Button>
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </Card>
              )}

              {/* 8. ALERTS & INCIDENTS */}
              {activeSection === 'alerts' && canAlerts && (
                <div className="space-y-6">
                  {actionMsg && (
                    <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex justify-between">
                      <span>{actionMsg}</span>
                      <button onClick={() => setActionMsg(null)} className="font-bold">×</button>
                    </div>
                  )}

                  {/* Active Alerts */}
                  <Card>
                    <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Active Alerts</h2>
                    {!alertsData || alertsData.active_alerts.length === 0 ? (
                      <EmptyState title="No Active Alerts" description="All monitored thresholds are healthy." />
                    ) : (
                      <div className="space-y-3 text-xs">
                        {alertsData.active_alerts.map((al) => (
                          <div key={al.id} className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 space-y-2">
                            <div className="flex items-start justify-between gap-2 flex-wrap">
                              <div>
                                <p className="font-bold text-rose-900">
                                  [{al.severity}] {al.title} — <span className="uppercase">{al.status}</span>
                                  {al.occurrence_count && al.occurrence_count > 1 ? ` (×${al.occurrence_count})` : ''}
                                </p>
                                <p className="text-rose-800 mt-0.5">{al.message}</p>
                                <p className="text-[11px] text-rose-700 mt-1 font-mono">
                                  Triggered: {al.triggered_at_ist} • Last seen: {al.last_seen_at_ist}
                                  {al.related_trace_id ? ` • Trace: ${al.related_trace_id}` : ''}
                                  {al.acknowledged_by ? ` • Ack by: ${al.acknowledged_by}` : ''}
                                </p>
                              </div>
                              <div className="flex gap-1.5 flex-wrap">
                                {canAcknowledge && al.status !== 'Acknowledged' && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={async () => {
                                      try {
                                        await api.acknowledgePlatformAlert(al.id);
                                        setActionMsg(`Alert #${al.id} acknowledged.`);
                                        await loadSectionData();
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    Acknowledge
                                  </Button>
                                )}
                                {canAcknowledge && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={async () => {
                                      try {
                                        const inc = await api.createPlatformIncident({
                                          title: `${al.title} (#${al.id})`,
                                          severity: al.severity === 'CRITICAL' ? 'CRITICAL' : 'WARNING',
                                          source_alert_id: al.id,
                                        });
                                        setActionMsg(`Incident #${inc.id} created from alert #${al.id}.`);
                                        await loadSectionData();
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    Create Incident
                                  </Button>
                                )}
                                {canResolve && (
                                  <Button
                                    size="sm"
                                    onClick={async () => {
                                      try {
                                        await api.resolvePlatformAlert(al.id);
                                        setActionMsg(`Alert #${al.id} resolved.`);
                                        await loadSectionData();
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    Resolve
                                  </Button>
                                )}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </Card>

                  {/* Incidents & Detail */}
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Incident History</h2>
                      {incidents.length === 0 ? (
                        <EmptyState title="No Incidents" description="No production incidents have been opened." />
                      ) : (
                        <div className="space-y-2.5 text-xs">
                          {incidents.map((inc) => (
                            <div
                              key={inc.id}
                              onClick={async () => {
                                try {
                                  const d = await api.getPlatformIncidentDetail(inc.id);
                                  setSelectedIncident(d);
                                  setIncidentRootCause(d.root_cause || '');
                                  setIncidentResolution(d.resolution_summary || '');
                                } catch (e: any) {
                                  setError(e.message);
                                }
                              }}
                              className={`p-3 rounded-xl border cursor-pointer transition-colors ${
                                selectedIncident?.id === inc.id
                                  ? 'bg-[#FCEDEC] border-[#A20D38]'
                                  : 'bg-[#FFF9F6] border-[#F0E1E1] hover:border-[#A20D38]/50'
                              }`}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-bold text-[#30232A]">#{inc.id} {inc.title}</span>
                                <Badge variant={inc.status === 'Resolved' ? 'success' : 'danger'}>{inc.status}</Badge>
                              </div>
                              <p className="text-[11px] text-[#786773] mt-1">
                                Severity: {inc.severity} • Started: {inc.started_at_ist} • Duration: {Math.floor(inc.duration_seconds / 60)}m
                                {inc.assigned_to_name ? ` • Assignee: ${inc.assigned_to_name}` : ''}
                              </p>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>

                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Incident Details</h2>
                      {!selectedIncident ? (
                        <EmptyState title="Select an Incident" description="Click an incident on the left to inspect timeline, notes, and resolution." />
                      ) : (
                        <div className="space-y-3 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <p className="font-bold text-sm text-[#30232A]">{selectedIncident.title}</p>
                            <Badge variant={selectedIncident.status === 'Resolved' ? 'success' : 'warning'}>
                              {selectedIncident.status}
                            </Badge>
                          </div>
                          {canAcknowledge && (
                            <div className="flex flex-wrap gap-1.5">
                              {(['Investigating', 'Mitigated'] as const).map((st) => (
                                <Button
                                  key={st}
                                  size="sm"
                                  variant="secondary"
                                  onClick={async () => {
                                    try {
                                      await api.updatePlatformIncident(selectedIncident.id, {
                                        status: st,
                                        root_cause: incidentRootCause || undefined,
                                      });
                                      const d = await api.getPlatformIncidentDetail(selectedIncident.id);
                                      setSelectedIncident(d);
                                      await loadSectionData();
                                    } catch (e: any) {
                                      setError(e.message);
                                    }
                                  }}
                                >
                                  Mark {st}
                                </Button>
                              ))}
                              {canResolve && (
                                <Button
                                  size="sm"
                                  onClick={async () => {
                                    try {
                                      await api.updatePlatformIncident(selectedIncident.id, {
                                        status: 'Resolved',
                                        root_cause: incidentRootCause || undefined,
                                        resolution_summary: incidentResolution || undefined,
                                      });
                                      const d = await api.getPlatformIncidentDetail(selectedIncident.id);
                                      setSelectedIncident(d);
                                      await loadSectionData();
                                    } catch (e: any) {
                                      setError(e.message);
                                    }
                                  }}
                                >
                                  Resolve Incident
                                </Button>
                              )}
                            </div>
                          )}

                          {canAcknowledge && (
                            <div className="space-y-2">
                              <input
                                type="text"
                                placeholder="Root cause (only if verified)"
                                value={incidentRootCause}
                                onChange={(e) => setIncidentRootCause(e.target.value)}
                                className="w-full px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                              />
                              <input
                                type="text"
                                placeholder="Resolution summary"
                                value={incidentResolution}
                                onChange={(e) => setIncidentResolution(e.target.value)}
                                className="w-full px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                              />
                            </div>
                          )}

                          <div>
                            <p className="font-semibold text-[#786773] uppercase mb-1">Investigation Notes</p>
                            <div className="space-y-1.5 max-h-36 overflow-y-auto">
                              {selectedIncident.notes.length === 0 ? (
                                <p className="text-[#786773]">No notes yet.</p>
                              ) : (
                                selectedIncident.notes.map((n) => (
                                  <div key={n.id} className="p-2 rounded-lg bg-[#FFF9F6] border border-[#F0E1E1]">
                                    <span className="font-bold">{n.author_name}</span>{' '}
                                    <span className="text-[#786773] font-mono">({n.created_at_ist})</span>: {n.note}
                                  </div>
                                ))
                              )}
                            </div>
                            {canAcknowledge && (
                              <div className="flex gap-2 mt-2">
                                <input
                                  type="text"
                                  placeholder="Add internal note..."
                                  value={incidentNoteText}
                                  onChange={(e) => setIncidentNoteText(e.target.value)}
                                  className="flex-1 px-3 py-1.5 rounded-lg border border-[#F0E1E1] text-xs"
                                />
                                <Button
                                  size="sm"
                                  onClick={async () => {
                                    if (!incidentNoteText.trim()) return;
                                    try {
                                      await api.addPlatformIncidentNote(selectedIncident.id, incidentNoteText.trim());
                                      setIncidentNoteText('');
                                      const d = await api.getPlatformIncidentDetail(selectedIncident.id);
                                      setSelectedIncident(d);
                                    } catch (e: any) {
                                      setError(e.message);
                                    }
                                  }}
                                >
                                  Add Note
                                </Button>
                              </div>
                            )}
                          </div>
                        </div>
                      )}
                    </Card>
                  </div>

                  {/* Alert History & Notifications */}
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Alert History (Resolved)</h2>
                      {!alertsData || alertsData.resolved_alerts.length === 0 ? (
                        <EmptyState title="No Resolved Alerts" description="Resolved alerts appear here." />
                      ) : (
                        <div className="space-y-2 text-xs">
                          {alertsData.resolved_alerts.map((al) => (
                            <div key={al.id} className="p-2.5 rounded-xl bg-emerald-50 border border-emerald-200 flex justify-between gap-2">
                              <div>
                                <p className="font-bold text-emerald-900">[{al.severity}] {al.title}</p>
                                <p className="text-emerald-800">{al.message}</p>
                              </div>
                              <span className="font-mono text-emerald-700 shrink-0">{al.resolved_at_ist || al.last_seen_at_ist}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>

                    <Card>
                      <h2 className="font-serif text-base font-bold text-[#30232A] mb-3">Notification History (Dashboard & Email)</h2>
                      {notifications.length === 0 ? (
                        <EmptyState title="No Notifications" description="Alert and recovery notifications will appear here." />
                      ) : (
                        <div className="space-y-2 text-xs max-h-64 overflow-y-auto">
                          {notifications.map((n) => (
                            <div key={n.id} className="p-2.5 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] flex justify-between items-start gap-2">
                              <div>
                                <p className="font-bold text-[#30232A]">
                                  [{n.channel}{n.notification_type ? `/${n.notification_type}` : ''}] {n.title}
                                </p>
                                <p className="text-[#786773]">{n.message}</p>
                                <p className="text-[11px] text-[#786773] font-mono">
                                  To: {n.recipient} • {n.created_at_ist}
                                  {n.retry_count ? ` • Retries: ${n.retry_count}/${n.max_retries}` : ''}
                                </p>
                                {n.failure_reason && <p className="text-rose-700 font-mono">Error: {n.failure_reason}</p>}
                              </div>
                              <div className="flex flex-col items-end gap-1 shrink-0">
                                <Badge variant={n.delivery_status === 'Delivered' ? 'success' : 'danger'}>
                                  {n.delivery_status}
                                </Badge>
                                {isOwner && n.channel === 'email' && n.delivery_status === 'Failed' && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={async () => {
                                      try {
                                        await api.retryPlatformNotification(n.id);
                                        await loadSectionData();
                                      } catch (e: any) {
                                        setError(e.message);
                                      }
                                    }}
                                  >
                                    Retry
                                  </Button>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </Card>
                  </div>

                  {/* Simplified Gmail Notification Settings (Owner Controlled) */}
                  {notifSettings && (
                    <Card>
                      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                        <h2 className="font-serif text-base font-bold text-[#30232A]">Gmail Notification Settings</h2>
                        <Badge variant={notifSettings.smtp_status.connected ? 'success' : 'warning'}>
                          {notifSettings.smtp_status.connected ? 'Gmail Connected' : 'Gmail Not Configured'}
                        </Badge>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs mb-4">
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Sender Email</p>
                          <p className="font-mono font-bold text-[#30232A] mt-1">{notifSettings.smtp_status.sender_email}</p>
                        </div>
                        <div className="p-3 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1]">
                          <p className="text-[#786773] uppercase font-semibold">Owner Recipient Email</p>
                          <p className="font-mono font-bold text-[#30232A] mt-1">
                            {notifSettings.smtp_status.owner_recipients.length > 0
                              ? notifSettings.smtp_status.owner_recipients.join(', ')
                              : 'No active Platform Owner email'}
                          </p>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-4 text-xs">
                        <div className="flex flex-wrap gap-4">
                          <label className="flex items-center gap-2 cursor-pointer">
                            <input
                              type="checkbox"
                              disabled={!isOwner}
                              checked={notifSettings.settings.email_enabled}
                              onChange={async (e) => {
                                await api.updatePlatformNotificationSettings({ email_enabled: e.target.checked });
                                await loadSectionData();
                              }}
                            />
                            <span className="font-semibold text-[#30232A]">Email Notifications Enabled</span>
                          </label>
                          <label className="flex items-center gap-2 cursor-pointer">
                            <input
                              type="checkbox"
                              disabled={!isOwner}
                              checked={notifSettings.settings.notify_on_recovery}
                              onChange={async (e) => {
                                await api.updatePlatformNotificationSettings({ notify_on_recovery: e.target.checked });
                                await loadSectionData();
                              }}
                            />
                            <span className="font-semibold text-[#30232A]">Recovery Emails Enabled</span>
                          </label>
                        </div>

                        {isOwner && (
                          <Button
                            size="sm"
                            onClick={async () => {
                              try {
                                const res = await api.sendPlatformTestEmail();
                                setActionMsg(`Test email delivered to ${res.recipient_masked}.`);
                                await loadSectionData();
                              } catch (e: any) {
                                setError(e.message);
                              }
                            }}
                          >
                            Send Test Email
                          </Button>
                        )}
                      </div>
                    </Card>
                  )}
                </div>
              )}

              {/* 9. ALERT RULES (OWNER ONLY) */}
              {activeSection === 'rules' && isOwner && (
                <Card>
                  <h2 className="font-serif text-base font-bold text-[#30232A] mb-4">Operational Alert Rules (Owner Only)</h2>
                  {alertRules.length === 0 ? (
                    <EmptyState title="No Rules Configured" description="Default rules will appear after backend evaluation." />
                  ) : (
                    <div className="space-y-3 text-xs">
                      {alertRules.map((rule) => (
                        <div key={rule.rule_key} className="p-3.5 rounded-xl bg-[#FFF9F6] border border-[#F0E1E1] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                          <div>
                            <p className="font-bold text-[#30232A]">{rule.display_name} ({rule.rule_key})</p>
                            <p className="text-[#786773]">{rule.description}</p>
                            <p className="font-mono text-[11px] text-[#786773] mt-1">
                              Threshold: {rule.threshold_value} • Window: {rule.evaluation_window_minutes}m • Cooldown: {rule.cooldown_minutes}m • Min Samples: {rule.min_sample_count}
                            </p>
                          </div>
                          <div className="flex items-center gap-2 shrink-0">
                            <Button
                              size="sm"
                              variant={rule.enabled ? 'secondary' : 'primary'}
                              onClick={async () => {
                                try {
                                  await api.updatePlatformAlertRule(rule.rule_key, { enabled: !rule.enabled });
                                  await loadSectionData();
                                } catch (e: any) {
                                  setError(e.message);
                                }
                              }}
                            >
                              {rule.enabled ? 'Disable' : 'Enable'}
                            </Button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>
              )}
            </>
          )}
        </main>
      </div>
    </div>
  );
};
