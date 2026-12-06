// One react-query hook per backend route. This file is the single place that knows the actual
// URL paths: pages never call `api.get`/`api.post` directly, so a backend route rename is a
// one-line change here instead of a grep-and-replace across every page.

import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query"
import { api } from "./client"
import type {
  AuditRun,
  AuditRunDetail,
  Demand,
  DemandTrace,
  DecisionRecordView,
  DeploymentPlan,
  DeploymentRun,
  DeploymentTargetType,
  EvolutionSuggestion,
  GraphFact,
  LearningHistoryEntry,
  CodeAccessLogEntry,
  MentorReview,
  PlatformSettings,
  Project,
  SkillSummary,
  ProjectMetrics,
  SecretScanRun,
  SecretScanRunDetail,
  SpecialistDefinition,
  SystemWarningEntry,
  UpdateProjectSettingsPayload,
  CatalogExport,
  CatalogImportItem,
  CatalogMeta,
  CatalogRule,
  RuleHistoryEntry,
  RuleSaveResult,
  RuleValidation,
} from "./types"

const enc = encodeURIComponent

// --- Projects ---------------------------------------------------------------------------------

export function useProjects() {
  return useQuery({ queryKey: ["projects"], queryFn: () => api.get<Project[]>("/projects") })
}

export function useSpecialists(slug: string) {
  return useQuery({
    queryKey: ["specialists", slug],
    queryFn: () => api.get<SpecialistDefinition[]>(`/projects/${enc(slug)}/specialists`),
    enabled: !!slug,
  })
}

// --- Demands ------------------------------------------------------------------------------------
// Polling: per-stage commits (ADR-0001) mean a running demand's trace changes visibly mid-flight;
// short refetchInterval while status is pending/running gives the "live pipeline" feel without a
// websocket, matching the same poll-based visibility the server-rendered dashboard was built for.

const IN_PROGRESS_STATUSES = new Set(["pending", "running"])

export function useDemands(slug: string) {
  return useQuery({
    queryKey: ["demands", slug],
    queryFn: () => api.get<Demand[]>(`/demands?project_slug=${enc(slug)}`),
    enabled: !!slug,
    refetchInterval: (query) => {
      const demands = query.state.data
      return demands?.some((d) => IN_PROGRESS_STATUSES.has(d.status)) ? 3000 : false
    },
  })
}

export function useDemandTrace(slug: string, demandId: number, options?: Partial<UseQueryOptions<DemandTrace>>) {
  return useQuery({
    queryKey: ["demand-trace", slug, demandId],
    queryFn: () => api.get<DemandTrace>(`/projects/${enc(slug)}/demands/${demandId}/trace`),
    enabled: !!slug && !!demandId,
    refetchInterval: (query) => (IN_PROGRESS_STATUSES.has(query.state.data?.demand.status ?? "") ? 3000 : false),
    ...options,
  })
}

export function useApproveDemand(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { approved_by: string; justification: string }) =>
      api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/approve`, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useRejectDemand(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { rejected_by: string; justification: string }) =>
      api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/reject`, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function usePauseDemand(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { paused_by: string }) =>
      api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/pause`, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useResumeDemand(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/resume`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useReopenDemand(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/reopen`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useRedoAnalysis(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/demands/${demandId}/redo`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useUpdateBusinessNotes(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (business_notes: string) => api.patch<Demand>(`/projects/${enc(slug)}/demands/${demandId}/business-notes`, { business_notes }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useCreateCorrection(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: {
      head_ref?: string
      base_ref?: string
      before_code?: string
      after_code?: string
      file_path?: string
      note?: string
      submitted_by?: string
    }) =>
      api.post<{ demand_id: number; status: string; origin_demand_id: number }>(
        `/projects/${enc(slug)}/demands/${demandId}/corrections`,
        payload,
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["demand-trace", slug, demandId] })
      queryClient.invalidateQueries({ queryKey: ["demands", slug] })
    },
  })
}

export function useSubmitDemand(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: {
      title: string
      description: string
      submitted_by?: string
      submitted_by_level?: string
      consult_repository?: boolean
      before_code?: string
      after_code?: string
      file_path?: string
    }) => api.post<{ demand_id: number; status: string }>("/demands", { project_slug: slug, ...payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["demands", slug] }),
  })
}

// --- Audits ---------------------------------------------------------------------------------

export function useAudits(slug: string) {
  return useQuery({
    queryKey: ["audits", slug],
    queryFn: () => api.get<AuditRun[]>(`/projects/${enc(slug)}/audits`),
    enabled: !!slug,
    refetchInterval: (query) => (query.state.data?.some((r) => IN_PROGRESS_STATUSES.has(r.status)) ? 3000 : false),
  })
}

export function useAuditDetail(slug: string, runId: number) {
  return useQuery({
    queryKey: ["audit-detail", slug, runId],
    queryFn: () => api.get<AuditRunDetail>(`/projects/${enc(slug)}/audits/${runId}`),
    enabled: !!slug && !!runId,
    refetchInterval: (query) => (IN_PROGRESS_STATUSES.has(query.state.data?.run.status ?? "") ? 3000 : false),
  })
}

export function useStartAudit(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ audit_run_id: number; status: string }>(`/projects/${enc(slug)}/audits`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["audits", slug] }),
  })
}

// --- Secret Scans -----------------------------------------------------------------------------

export function useSecretScans(slug: string) {
  return useQuery({
    queryKey: ["secret-scans", slug],
    queryFn: () => api.get<SecretScanRun[]>(`/projects/${enc(slug)}/secret-scans`),
    enabled: !!slug,
    refetchInterval: (query) => (query.state.data?.some((r) => IN_PROGRESS_STATUSES.has(r.status)) ? 3000 : false),
  })
}

export function useSecretScanDetail(slug: string, runId: number) {
  return useQuery({
    queryKey: ["secret-scan-detail", slug, runId],
    queryFn: () => api.get<SecretScanRunDetail>(`/projects/${enc(slug)}/secret-scans/${runId}`),
    enabled: !!slug && !!runId,
    refetchInterval: (query) => (IN_PROGRESS_STATUSES.has(query.state.data?.run.status ?? "") ? 3000 : false),
  })
}

export function useStartSecretScan(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ scan_run_id: number; status: string }>(`/projects/${enc(slug)}/secret-scans`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["secret-scans", slug] }),
  })
}

// --- Metrics / decisions / knowledge / learning ------------------------------------------------

export function useMetrics(slug: string) {
  return useQuery({
    queryKey: ["metrics", slug],
    queryFn: () => api.get<ProjectMetrics>(`/projects/${enc(slug)}/metrics`),
    enabled: !!slug,
  })
}

export function useDecisions(slug: string, params: { role?: string; q?: string }) {
  const search = new URLSearchParams()
  if (params.role) search.set("role", params.role)
  if (params.q) search.set("q", params.q)
  const qs = search.toString()
  return useQuery({
    queryKey: ["decisions", slug, params.role ?? "", params.q ?? ""],
    queryFn: () => api.get<DecisionRecordView[]>(`/projects/${enc(slug)}/decisions${qs ? `?${qs}` : ""}`),
    enabled: !!slug,
  })
}

export function useKnowledgeGraph(slug: string, limit = 200) {
  return useQuery({
    queryKey: ["knowledge-graph", slug, limit],
    queryFn: () => api.get<GraphFact[]>(`/projects/${enc(slug)}/knowledge-graph?limit=${limit}`),
    enabled: !!slug,
  })
}

export function useLearningHistory(slug: string, q?: string) {
  return useQuery({
    queryKey: ["learning", slug, q ?? ""],
    queryFn: () => api.get<LearningHistoryEntry[]>(`/projects/${enc(slug)}/learning${q ? `?q=${enc(q)}` : ""}`),
    enabled: !!slug,
  })
}

// --- Evolution (Módulo 15) --------------------------------------------------------------------

export function useEvolutionSuggestions(slug: string) {
  return useQuery({
    queryKey: ["evolution", slug],
    queryFn: () => api.get<EvolutionSuggestion[]>(`/projects/${enc(slug)}/evolution`),
    enabled: !!slug,
  })
}

export function useAnalyzeEvolutionNow(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<EvolutionSuggestion[]>(`/projects/${enc(slug)}/evolution/analyze`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["evolution", slug] }),
  })
}

export function useReviewEvolutionSuggestion(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ suggestionId, status }: { suggestionId: number; status: "accepted" | "dismissed" }) =>
      api.post<EvolutionSuggestion>(`/projects/${enc(slug)}/evolution/${suggestionId}/review`, { status }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["evolution", slug] }),
  })
}

// --- Modo Mentor ------------------------------------------------------------------------------

export function useMentorReview(slug: string, demandId: number) {
  return useQuery({
    queryKey: ["mentor-review", slug, demandId],
    queryFn: () => api.get<MentorReview>(`/projects/${enc(slug)}/demands/${demandId}/mentor-review`),
    enabled: !!slug && !!demandId,
    retry: false, // a 404 here means "no review yet", not a transient failure worth retrying
  })
}

export function useSubmitMentorQuiz(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { answers: number[]; answered_by?: string; answered_by_level?: string }) =>
      api.post<MentorReview>(`/projects/${enc(slug)}/demands/${demandId}/mentor-review`, payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["mentor-review", slug, demandId] }),
  })
}

export function useSkillSummary(slug: string) {
  return useQuery({
    queryKey: ["skills", slug],
    queryFn: () => api.get<SkillSummary[]>(`/projects/${enc(slug)}/skills`),
  })
}

export function useCodeAccessLog(slug: string) {
  return useQuery({
    queryKey: ["code-access-log", slug],
    queryFn: () => api.get<CodeAccessLogEntry[]>(`/projects/${enc(slug)}/code-access-log`),
  })
}

// Global, not project-scoped — see interface/api/routes_system_warnings.py.
export function useSystemWarnings() {
  return useQuery({
    queryKey: ["system-warnings"],
    queryFn: () => api.get<SystemWarningEntry[]>("/system-warnings"),
  })
}

export function useMentorReviewsPending(slug: string) {
  return useQuery({
    queryKey: ["mentor-reviews-pending", slug],
    queryFn: () => api.get<MentorReview[]>(`/projects/${enc(slug)}/mentor-reviews`),
    enabled: !!slug,
  })
}

// --- Settings ------------------------------------------------------------------------------

export function usePlatformSettings() {
  return useQuery({
    queryKey: ["platform-settings"],
    queryFn: () => api.get<PlatformSettings>("/settings"),
  })
}

export function useUpdateProjectSettings(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: UpdateProjectSettingsPayload) => api.patch<Project>(`/projects/${enc(slug)}/settings`, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["projects"] })
    },
  })
}

export interface RepositoryConnectionResult {
  connected: boolean
  path: string | null
  error: string | null
}

export function useTestRepositoryConnection(slug: string) {
  return useMutation({
    mutationFn: () => api.post<RepositoryConnectionResult>(`/projects/${enc(slug)}/test-repository-connection`),
  })
}

export interface AzureDevOpsConnectionResult {
  connected: boolean
  error: string | null
}

export function useTestAzureDevOpsConnection(slug: string) {
  return useMutation({
    mutationFn: () => api.post<AzureDevOpsConnectionResult>(`/projects/${enc(slug)}/test-azure-devops-connection`),
  })
}

// --- Git-diff code review ---------------------------------------------------------------------

export function useSubmitGitDiffReview(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { base_ref: string; head_ref: string; work_item_ids?: number[] }) =>
      api.post<{ demand_id: number; status: string }>(`/projects/${enc(slug)}/code-reviews`, payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["demands", slug] }),
  })
}

// One row per Azure DevOps pull request found for the query (by branch, requirement or PR id),
// then one per matching branch without any — see code_review_service.search_review_candidates.
export interface ReviewCandidate {
  branch: string
  head_ref: string
  base_ref: string | null
  work_item_id: number | null
  pull_request_id: number | null
  pull_request_title: string | null
  pull_request_status: string | null
  target_branch: string | null
  created_by: string | null
  created_at: string | null
  matched_by: string
}

export function useSearchGitBranches(slug: string, query: string) {
  return useQuery({
    queryKey: ["git-branches", slug, query],
    queryFn: () =>
      api.get<ReviewCandidate[]>(`/projects/${enc(slug)}/code-reviews/candidates?q=${encodeURIComponent(query)}`),
    enabled: !!slug && query.trim().length >= 2,
  })
}

// --- Deployment (Módulo de Implantação) ---------------------------------------------------

function targetsQueryString(targets: string[] | undefined): string {
  if (!targets || targets.length === 0) return ""
  const params = new URLSearchParams()
  for (const t of targets) params.append("targets", t)
  return `?${params.toString()}`
}

export function useDeploymentTargets(slug: string, enabled: boolean, demandId?: number) {
  return useQuery({
    queryKey: ["deployment-targets", slug, demandId],
    queryFn: () =>
      api.get<{ targets: { name: string; type: DeploymentTargetType; suggested: boolean }[] }>(
        `/projects/${enc(slug)}/deployment-targets${demandId ? `?demand_id=${demandId}` : ""}`
      ),
    enabled: enabled && !!slug,
  })
}

export interface DeploymentConnectionTestResult {
  success: boolean
  detail: string
  error: string | null
  self_targeting: boolean
}

// Called from Settings before a database target's connection string is ever saved (ADR-0037) —
// pass `connection_string` for what's currently typed (not yet saved), or `target_name` to test
// an existing target's already-stored secret (the form never has that real value to send back).
export function useTestDeploymentTargetConnection(slug: string) {
  return useMutation({
    mutationFn: (payload: { connection_string: string } | { target_name: string }) =>
      api.post<DeploymentConnectionTestResult>(`/projects/${enc(slug)}/deployment-targets/test-connection`, payload),
  })
}

export function useDeploymentPlan(slug: string, demandId: number, enabled: boolean, targets?: string[]) {
  return useQuery({
    queryKey: ["deployment-plan", slug, demandId, targets],
    queryFn: () =>
      api.get<DeploymentPlan>(`/projects/${enc(slug)}/demands/${demandId}/deployment-plan${targetsQueryString(targets)}`),
    enabled: enabled && !!slug && !!demandId,
  })
}

export function useStartDeployment(slug: string, demandId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    // The object form carries the override required when the Committee's latest verdict is not
    // an approval (deployment_service.DeploymentGate) — who confirms and why.
    mutationFn: (request: string[] | { targets: string[]; override_by: string; override_reason: string }) =>
      Array.isArray(request)
        ? api.post<{ deployment_run_id: number; status: string }>(
            `/projects/${enc(slug)}/demands/${demandId}/deployments${targetsQueryString(request)}`
          )
        : api.post<{ deployment_run_id: number; status: string }>(
            `/projects/${enc(slug)}/demands/${demandId}/deployments${targetsQueryString(request.targets)}`,
            { override_by: request.override_by, override_reason: request.override_reason }
          ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["deployments", slug] }),
  })
}

export function useDeployments(slug: string) {
  return useQuery({
    queryKey: ["deployments", slug],
    queryFn: () => api.get<DeploymentRun[]>(`/projects/${enc(slug)}/deployments`),
    enabled: !!slug,
  })
}

const DEPLOYMENT_IN_PROGRESS = new Set(["pending", "running"])

export function useDeploymentDetail(slug: string, runId: number | null) {
  return useQuery({
    queryKey: ["deployment-detail", slug, runId],
    queryFn: () => api.get<DeploymentRun>(`/projects/${enc(slug)}/deployments/${runId}`),
    enabled: !!slug && !!runId,
    refetchInterval: (query) => (DEPLOYMENT_IN_PROGRESS.has(query.state.data?.status ?? "") ? 2000 : false),
  })
}

export function useRevertDeployment(slug: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (runId: number) => api.post<{ deployment_run_id: number; status: string }>(`/projects/${enc(slug)}/deployments/${runId}/revert`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["deployments", slug] }),
  })
}

// --- Rule catalog (PLANO-DIFSEC E2) -------------------------------------------------------------
// Global, not project-scoped: one catalog for the whole system.

export function useCatalogMeta() {
  return useQuery({ queryKey: ["catalog-meta"], queryFn: () => api.get<CatalogMeta>("/catalog/meta") })
}

export function useCatalogRules() {
  return useQuery({ queryKey: ["catalog-rules"], queryFn: () => api.get<CatalogRule[]>("/catalog/rules") })
}

export function useRuleHistory(regraId: string | null) {
  return useQuery({
    queryKey: ["catalog-history", regraId],
    queryFn: () => api.get<RuleHistoryEntry[]>(`/catalog/rules/${enc(regraId ?? "")}/history`),
    enabled: !!regraId,
  })
}

export function useValidateRule() {
  return useMutation({
    mutationFn: (rule: CatalogRule) => api.post<RuleValidation>(`/catalog/rules/${enc(rule.id)}/validate`, { regra: rule }),
  })
}

export function useSaveRule() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { regra: CatalogRule; alterado_por: string; motivo: string }) =>
      api.put<RuleSaveResult>(`/catalog/rules/${enc(payload.regra.id)}`, payload),
    onSuccess: (_result, payload) => {
      queryClient.invalidateQueries({ queryKey: ["catalog-rules"] })
      queryClient.invalidateQueries({ queryKey: ["catalog-history", payload.regra.id] })
    },
  })
}

export function useExportCatalog() {
  return useMutation({ mutationFn: () => api.get<CatalogExport>("/catalog/export") })
}

export function useImportCatalog() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: { catalogo: unknown; alterado_por: string; motivo: string }) =>
      api.post<CatalogImportItem[]>("/catalog/import", payload),
    onSuccess: () =>
      queryClient.invalidateQueries({ predicate: (query) => String(query.queryKey[0]).startsWith("catalog-") }),
  })
}
