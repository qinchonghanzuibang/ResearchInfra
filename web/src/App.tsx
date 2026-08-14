import { lazy, Suspense, useEffect, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import * as Dialog from "@radix-ui/react-dialog"
import * as Tooltip from "@radix-ui/react-tooltip"
import {
  Activity,
  Bot,
  Boxes,
  Command,
  FileSearch,
  FolderKanban,
  GitGraph,
  Inbox,
  Library,
  MessageSquareText,
  Moon,
  PanelLeftClose,
  Search,
  Settings,
  Sun,
  UploadCloud,
  Repeat2,
  X,
} from "lucide-react"
import { NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom"

import { api } from "./api"
import { ErrorState, LoadingState, StatusBadge } from "./components"
import { AgentsPage } from "./pages/AgentsPage"
import { HomePage } from "./pages/HomePage"
import { ImportPage } from "./pages/ImportPage"
import { InboxPage } from "./pages/InboxPage"
import { ProjectsPage } from "./pages/ProjectsPage"
import { ResearchAssistantPage } from "./pages/ResearchAssistantPage"
import { SearchPage } from "./pages/SearchPage"
import { SettingsPage } from "./pages/SettingsPage"
import { WorkspaceLauncher } from "./pages/WorkspaceLauncher"
import type { LauncherStatus, ObjectResponse, Workspace } from "./types"

const EvidenceGraphPage = lazy(() => import("./pages/EvidenceGraphPage").then((module) => ({ default: module.EvidenceGraphPage })))
const LibraryPage = lazy(() => import("./pages/LibraryPage").then((module) => ({ default: module.LibraryPage })))
const ProjectPage = lazy(() => import("./pages/ProjectPage").then((module) => ({ default: module.ProjectPage })))

const navigation = [
  { label: "Home", to: "/", icon: Activity },
  { label: "Import", to: "/import", icon: UploadCloud },
  { label: "Inbox", to: "/inbox", icon: Inbox },
  { label: "Library", to: "/library", icon: Library },
  { label: "Projects", to: "/projects", icon: FolderKanban },
  { label: "Evidence Graph", to: "/graph", icon: GitGraph },
  { label: "Research Assistant", to: "/assistant", icon: MessageSquareText },
  { label: "Agents", to: "/agents", icon: Bot },
  { label: "Settings", to: "/settings", icon: Settings },
]

export default function App() {
  const launcher = useQuery({
    queryKey: ["launcher"],
    queryFn: () => api<ObjectResponse<LauncherStatus>>("/launcher/status"),
  })
  const workspace = useQuery({
    queryKey: ["workspace"],
    queryFn: () => api<Workspace>("/workspace"),
    enabled: Boolean(launcher.data?.item.selected),
  })
  const diagnostics = useQuery({
    queryKey: ["diagnostics"],
    queryFn: () => api<ObjectResponse<any>>("/diagnostics"),
    refetchInterval: 30_000,
    enabled: Boolean(launcher.data?.item.selected),
  })
  const [collapsed, setCollapsed] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [theme, setTheme] = useState(() => localStorage.getItem("ri-theme") ?? "system")

  useEffect(() => {
    const effective =
      theme === "system"
        ? window.matchMedia("(prefers-color-scheme: dark)").matches
          ? "dark"
          : "light"
        : theme
    document.documentElement.dataset.theme = effective
    localStorage.setItem("ri-theme", theme)
  }, [theme])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault()
        setSearchOpen(true)
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [])

  if (launcher.isLoading) return <LoadingState label="Opening ResearchInfra" />
  if (launcher.error) return <ErrorState error={launcher.error} retry={() => launcher.refetch()} />
  if (!launcher.data?.item.selected) return <WorkspaceLauncher status={launcher.data!.item} />
  if (workspace.isLoading) return <LoadingState label="Opening ResearchInfra workspace" />
  if (workspace.error) return <ErrorState error={workspace.error} retry={() => workspace.refetch()} />

  const indexState = diagnostics.data?.item.index?.state ?? "checking"
  const warningCount = diagnostics.data?.item.warnings?.length ?? 0

  return (
    <Tooltip.Provider delayDuration={250}>
      <div className={`app-shell ${collapsed ? "nav-collapsed" : ""}`}>
        <aside className="sidebar">
          <div className="brand-row">
            <div className="brand-mark" aria-hidden="true"><Boxes size={17} /></div>
            {!collapsed && (
              <div className="brand-copy">
                <strong>ResearchInfra</strong>
                <span>Workbench</span>
              </div>
            )}
            <Tooltip.Root>
              <Tooltip.Trigger asChild>
                <button
                  className="icon-button collapse-button"
                  onClick={() => setCollapsed((value) => !value)}
                  aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
                >
                  <PanelLeftClose size={17} />
                </button>
              </Tooltip.Trigger>
              <Tooltip.Portal><Tooltip.Content className="tooltip">Toggle navigation</Tooltip.Content></Tooltip.Portal>
            </Tooltip.Root>
          </div>

          {!collapsed && (
            <button className="command-button" onClick={() => setSearchOpen(true)}>
              <Search size={15} />
              <span>Search workspace</span>
              <kbd>⌘ K</kbd>
            </button>
          )}

          <nav className="nav-list" aria-label="Primary navigation">
            {navigation.map(({ label, to, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                title={collapsed ? label : undefined}
                aria-label={collapsed ? label : undefined}
                className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}
              >
                <Icon size={17} />
                {!collapsed && <span>{label}</span>}
              </NavLink>
            ))}
          </nav>

          <div className="sidebar-footer">
            {!collapsed && (
              <div className="workspace-card">
                <FileSearch size={16} />
                <div>
                  <strong>{workspace.data?.name}</strong>
                  <span>{workspace.data?.schema_version} schema</span>
                </div>
              </div>
            )}
            <div className="sidebar-controls">
              <Tooltip.Root>
                <Tooltip.Trigger asChild>
                  <button
                    className="icon-button"
                    aria-label="Toggle appearance"
                    onClick={() => setTheme((value) => value === "dark" ? "light" : "dark")}
                  >
                    {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
                  </button>
                </Tooltip.Trigger>
                <Tooltip.Portal><Tooltip.Content className="tooltip">Toggle appearance</Tooltip.Content></Tooltip.Portal>
              </Tooltip.Root>
              {!collapsed && <StatusBadge value={warningCount ? `${warningCount} warning` : indexState} />}
              {launcher.data.item.switching_enabled && <Tooltip.Root><Tooltip.Trigger asChild><button className="icon-button" aria-label="Switch workspace" onClick={async () => { await api("/launcher/switch", { method: "POST" }); window.location.assign("/") }}><Repeat2 size={16} /></button></Tooltip.Trigger><Tooltip.Portal><Tooltip.Content className="tooltip">Switch workspace</Tooltip.Content></Tooltip.Portal></Tooltip.Root>}
            </div>
          </div>
        </aside>

        <main className="main-content">
          <Suspense fallback={<LoadingState />}>
            <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/import" element={<ImportPage />} />
              <Route path="/inbox" element={<InboxPage />} />
              <Route path="/library" element={<LibraryPage />} />
              <Route path="/projects" element={<ProjectsPage />} />
              <Route path="/projects/:projectId" element={<ProjectPage />} />
              <Route path="/graph" element={<EvidenceGraphPage />} />
              <Route path="/assistant" element={<ResearchAssistantPage />} />
              <Route path="/agents" element={<AgentsPage />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="/search" element={<SearchPage />} />
            </Routes>
          </Suspense>
        </main>
        <CommandDialog open={searchOpen} onOpenChange={setSearchOpen} />
      </div>
    </Tooltip.Provider>
  )
}

function CommandDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const [query, setQuery] = useState("")

  useEffect(() => {
    onOpenChange(false)
  }, [location.pathname, onOpenChange])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!query.trim()) return
    navigate(`/search?q=${encodeURIComponent(query.trim())}`)
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="dialog-overlay" />
        <Dialog.Content className="command-dialog" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">Search workspace</Dialog.Title>
          <form onSubmit={submit} className="command-search">
            <Command size={18} />
            <input autoFocus value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search papers, claims, runs, drafts…" />
            <Dialog.Close className="icon-button" aria-label="Close search"><X size={17} /></Dialog.Close>
          </form>
          <div className="command-hint">Searches canonical files through the disposable workspace index.</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
