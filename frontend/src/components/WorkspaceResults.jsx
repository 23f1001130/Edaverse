import React, { useState, useEffect, useRef, Suspense } from 'react'
import HeaderPicker from './HeaderPicker.jsx'
import AnalysisScope from './AnalysisScope.jsx'
import ToastContainer from './ToastContainer.jsx'
import { apiFetch, downloadFile } from '../services/api.js'
import { fireToast, getSetting, TOUR_REPLAY_EVENT } from '../services/toast.js'
import './WorkspaceResults.css'

const OverviewTab           = React.lazy(() => import('./tabs/OverviewTab.jsx'))
const DistributionsTab      = React.lazy(() => import('./tabs/DistributionsTab.jsx'))
const CorrelationsTab       = React.lazy(() => import('./tabs/CorrelationsTab.jsx'))
const TargetTab             = React.lazy(() => import('./tabs/TargetTab.jsx'))
const CleaningTab           = React.lazy(() => import('./tabs/CleaningTab.jsx'))
const FeatureEngineeringTab = React.lazy(() => import('./tabs/FeatureEngineeringTab.jsx'))
const StepsTab              = React.lazy(() => import('./tabs/StepsTab.jsx'))
const AINarrative           = React.lazy(() => import('./AINarrative.jsx'))
const WorkspaceTour         = React.lazy(() => import('./WorkspaceTour.jsx'))

const BASE = import.meta.env.VITE_API_URL || ''

const TABS = ['Overview', 'Distributions', 'Correlations', 'Target Analysis', 'Cleaning Report', 'Feature Engineering', 'Steps Applied']

async function getAuthHeaders() {
  try {
    const token = await window.Clerk?.session?.getToken()
    if (token) return { Authorization: `Bearer ${token}` }
  } catch {}
  return {}
}

const ColumnRow = React.memo(function ColumnRow({ col, active, onClick }) {
  const isNum = ['integer', 'float'].includes(col.type)
  const pct = col.null_pct || 0
  const barColor = pct === 0 ? 'var(--green)' : pct < 10 ? 'var(--amber)' : 'var(--red)'
  return (
    <button className={`col-row ${active ? 'active' : ''}`} onClick={onClick} type="button" aria-pressed={active}>
      <div className="col-row-top">
        <span className="col-row-name">{col.name}</span>
        <span className={`col-row-tag ${isNum ? 'num' : 'cat'}`}>{isNum ? 'NUM' : 'CAT'}</span>
      </div>
      <div className="col-row-bar">
        <div className="col-row-bar-track">
          <div className="col-row-bar-fill" style={{ width: `${Math.max(pct, 1)}%`, background: barColor }} />
        </div>
        <span className="col-row-pct">{pct}%</span>
      </div>
    </button>
  )
})

export default function WorkspaceResults({ data: initialData, onReparse, reparsing, onReset, themeControl }) {
  const [data, setData] = useState(initialData)
  const [tab, setTab] = useState('Overview')
  const [visitedTabs, setVisitedTabs] = useState(new Set(['Overview']))
  const [search, setSearch] = useState('')
  const [columnsOpen, setColumnsOpen] = useState(true)
  const [activeCol, setActiveCol] = useState(null)
  const [eda, setEda] = useState(null)
  const [edaLoading, setEdaLoading] = useState(true)
  const [edaRunning, setEdaRunning] = useState(true)
  const [edaStage, setEdaStage] = useState({ label: 'Initializing…', progress: 0 })
  const [edaError, setEdaError] = useState(false)
  const [edaErrorMessage, setEdaErrorMessage] = useState('')
  const [narrativeOpen, setNarrativeOpen] = useState(false)
  const [showTour, setShowTour] = useState(false)
  const edaAbortRef = useRef(null)
  const edaDoneRef = useRef(false)  // fire EDA toast only once per dataset
  const tabRefs = useRef([])

  useEffect(() => { setData(initialData); edaDoneRef.current = false }, [initialData])

  // Listen for tour replay event from Settings
  useEffect(() => {
    function handle() { setShowTour(true) }
    window.addEventListener(TOUR_REPLAY_EVENT, handle)
    return () => window.removeEventListener(TOUR_REPLAY_EVENT, handle)
  }, [])

  function refreshEda(dataset = data) {
    if (!dataset?.id) return
    if (edaAbortRef.current) edaAbortRef.current.abort()
    const controller = new AbortController()
    edaAbortRef.current = controller
    setEdaLoading(true)
    setEdaRunning(true)
    setEdaError(false)
    setEdaErrorMessage('')
    setEdaStage({ label: 'Initializing…', progress: 0 })

    getAuthHeaders().then(headers => {
      if (controller.signal.aborted) return
      fetch(`${BASE}/api/datasets/${dataset.id}/eda/stream`, { headers, signal: controller.signal })
        .then(r => {
          if (controller.signal.aborted) return
          if (!r.ok || !r.body) {
            return r.json().catch(() => ({})).then(body => { if (!controller.signal.aborted) {
              setEdaErrorMessage(r.status === 404 ? 'This dataset is unavailable for the current session. Open it from History or sign in with the account that uploaded it.' : body.detail || `The analysis server returned HTTP ${r.status}.`)
              setEdaError(true); setEdaLoading(false); setEdaRunning(false)
            } })
          }
          const reader = r.body.getReader()
          const dec = new TextDecoder()
          let buf = ''
          let completed = false
          function pump() {
            return reader.read().then(({ done, value }) => {
              if (controller.signal.aborted) return
              if (done) {
                setEdaLoading(false)
                setEdaRunning(false)
                if (!completed) setEdaError(true)
                return
              }
              buf += dec.decode(value, { stream: true })
              const lines = buf.split('\n')
              buf = lines.pop()
              for (const line of lines) {
                if (!line.startsWith('data: ')) continue
                try {
                  const ev = JSON.parse(line.slice(6))
                  setEdaStage({ label: ev.label || ev.stage, progress: ev.progress })
                  if (['preview', 'batch'].includes(ev.stage) && ev.data) {
                    setEda(ev.data)
                    setEdaLoading(false)
                  }
                  if (ev.progress >= 1.0 && ev.data) {
                    completed = true
                    setEda(ev.data)
                    setEdaLoading(false)
                    setEdaRunning(false)
                    if (!edaDoneRef.current) {
                      edaDoneRef.current = true
                      if (getSetting('notifications.eda_complete', true)) {
                        fireToast('EDA analysis ready', 'success')
                      }
                      // Show workspace tour on first-ever EDA load
                      if (!localStorage.getItem('edaverse_workspace_tour_seen')) {
                        setTimeout(() => setShowTour(true), 600)
                      }
                    }
                  }
                  if (ev.stage === 'error') { setEdaErrorMessage(ev.data?.error || 'The server interrupted analysis.'); setEdaError(true); setEdaLoading(false); setEdaRunning(false) }
                } catch {}
              }
              return pump()
            })
          }
          return pump()
        })
        .catch(err => { if (!controller.signal.aborted && err.name !== 'AbortError') { setEdaError(true); setEdaLoading(false); setEdaRunning(false) } })
    })
  }

  function goTab(t) {
    setTab(t)
    setVisitedTabs(prev => { const n = new Set(prev); n.add(t); return n })
  }

  function handleTabKeyDown(event, index) {
    let next
    if (event.key === 'ArrowRight') next = (index + 1) % TABS.length
    else if (event.key === 'ArrowLeft') next = (index + TABS.length - 1) % TABS.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = TABS.length - 1
    else return
    event.preventDefault()
    goTab(TABS[next])
    tabRefs.current[next]?.focus()
  }

  function handleDataUpdate(updated) {
    if (updated) { setData(updated); setActiveCol(null); }
    refreshEda(updated || data)
  }

  async function viewReport() {
    // Open the tab synchronously, inside the click: browsers block window.open()
    // once an await has run, and the report takes a moment to generate.
    const win = window.open('', '_blank')
    try {
      const response = await apiFetch(`${BASE}/api/datasets/${data.id}/report?inline=true`)
      if (!response.ok) throw new Error('Report unavailable')
      const url = URL.createObjectURL(new Blob([await response.blob()], { type: 'text/html' }))
      if (win && !win.closed) win.location.href = url
      else window.open(url, '_blank')
      setTimeout(() => URL.revokeObjectURL(url), 60000)
    } catch {
      if (win && !win.closed) win.close()
      fireToast('Could not generate the report. Please try again.', 'error')
    }
  }

  async function exportCsv() {
    if (!data.id) return
    try {
      await downloadFile(`${BASE}/api/datasets/${data.id}/export`, (data.filename?.replace(/\.[^.]+$/, '') || 'dataset') + '.csv')
    } catch {
      fireToast('Could not export the dataset. Please try again.', 'error')
    }
  }

  async function openNotebookInColab() {
    if (!data.id) return
    try {
      const r = await apiFetch(`${BASE}/api/datasets/${data.id}/notebook`)
      if (!r.ok) {
        fireToast('Could not generate the notebook. Please try again.', 'error')
        return
      }
      const blob = await r.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = (data.filename?.replace(/\.[^.]+$/, '') || 'workflow') + '_workflow.ipynb'
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      setTimeout(() => URL.revokeObjectURL(url), 30000)
      // Colab can't auto-load a locally generated file — there's no hosted URL to point it
      // at, so the clearest thing we can do is download it and tell the user the one manual
      // step left, then land them on Colab's own upload picker instead of a blank notebook.
      fireToast('Notebook downloaded — in the Colab tab, use File → Upload notebook to open it', 'success')
      setTimeout(() => window.open('https://colab.research.google.com/', '_blank'), 0)
    } catch {
      fireToast('Could not generate the notebook. Please try again.', 'error')
    }
  }

  useEffect(() => {
    setEda(null)
    if (!data.id) { setEdaLoading(false); setEdaRunning(false); setEdaError(false); return }
    refreshEda()
    return () => edaAbortRef.current?.abort()
  }, [data.id])

  const filteredCols = data.schema.filter(c =>
    c.name.toLowerCase().includes(search.toLowerCase())
  )

  return (
    <div className="wr">
      {showTour && <Suspense fallback={null}><WorkspaceTour onDone={() => setShowTour(false)} /></Suspense>}
      <ToastContainer />
      <div className="wr-topbar" data-tour="topbar">
        <div className="wr-breadcrumb">
          <button
            className={`wr-sidebar-toggle${columnsOpen ? ' is-open' : ''}`}
            type="button"
            onClick={() => setColumnsOpen(open => !open)}
            aria-expanded={columnsOpen}
            aria-controls="workspace-columns"
            aria-label={columnsOpen ? 'Close column sidebar' : 'Open column sidebar'}
            title={columnsOpen ? 'Close sidebar' : 'Open sidebar'}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <rect x="3" y="3" width="18" height="18" rx="2"/>
              <path d="M9 3v18"/>
              {columnsOpen ? <path d="m16 15-3-3 3-3"/> : <path d="m14 9 3 3-3 3"/>}
            </svg>
          </button>
          <span className="wr-bc-workspace" onClick={onReset} style={{cursor:'pointer'}}>My Workspace</span>
          <span className="wr-bc-sep">/</span>
          <span className="wr-bc-file">{data.filename}</span>
          {(() => {
            if (edaError) return <span className="wr-eda-badge error">EDA unavailable</span>
            if (edaRunning) return <span className="wr-eda-badge running">{edaStage.label}</span>
            const milestones = [
              { label: 'EDA analyzed',          done: eda !== null },
              { label: 'Distributions explored', done: visitedTabs.has('Distributions') },
              { label: 'Correlations explored',  done: visitedTabs.has('Correlations') },
              { label: 'Target analysis done',   done: visitedTabs.has('Target Analysis') },
              { label: 'Cleaning reviewed',      done: visitedTabs.has('Cleaning Report') },
              { label: 'Cleaning applied',       done: (data.workflow?.applied_cleaning_fix_ids?.length || 0) > 0 },
              { label: 'Features engineered',    done: (data.workflow?.applied_feature_op_ids?.length || 0) > 0 },
            ]
            const done = milestones.filter(m => m.done).length
            const total = milestones.length
            const tooltip = milestones.map(m => `${m.done ? '✓' : '○'} ${m.label}`).join('\n')
            return (
              <span
                className={`wr-eda-badge ${done === total ? 'complete' : 'running'}`}
                data-tour="eda-badge"
                title={tooltip}
                style={{cursor:'default'}}
              >
                {done} / {total} steps
                <span style={{
                  display:'inline-block', marginLeft:6, width:32, height:4,
                  background:'var(--border-default)', borderRadius:2, verticalAlign:'middle',
                }}>
                  <span style={{
                    display:'block', height:'100%', borderRadius:2,
                    width:`${Math.round(done/total*100)}%`,
                    background: done === total ? 'var(--green)' : 'var(--accent)',
                    transition:'width .4s',
                  }} />
                </span>
              </span>
            )
          })()}
        </div>
        <div className="wr-actions" data-tour="actions">
          {themeControl}
          <button className="wr-narrative-btn" data-tour="ai-btn" onClick={() => setNarrativeOpen(true)} title="AI Narrative">
            <svg className="wr-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/>
              <path d="M5 3v4M3 5h4M19 17v4M17 19h4"/>
            </svg>
            AI Narrative
          </button>
          <button className="wr-export-btn" onClick={exportCsv} title="Export current data as CSV">
            <svg className="wr-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
              <polyline points="7 10 12 15 17 10"/>
              <line x1="12" y1="15" x2="12" y2="3"/>
            </svg>
            Export
          </button>
          <button className="wr-export-btn" onClick={viewReport} title="View HTML Report in new tab">
            <svg className="wr-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
              <polyline points="14 2 14 8 20 8"/>
              <line x1="16" y1="13" x2="8" y2="13"/>
              <line x1="16" y1="17" x2="8" y2="17"/>
            </svg>
            Report
          </button>
          <button className="wr-export-btn" onClick={openNotebookInColab} title="Open as Jupyter Notebook">
            <svg className="wr-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="16 18 22 12 16 6"/>
              <polyline points="8 6 2 12 8 18"/>
            </svg>
            Notebook
          </button>
        </div>
      </div>

      <div className="wr-body">
        <aside className="wr-colbar" data-tour="colbar" id="workspace-columns" aria-label="Dataset columns" hidden={!columnsOpen}>
          <div className="wr-colbar-header">
            <span>COLUMNS</span>
            <span className="wr-colbar-count">{search ? `${filteredCols.length} / ${data.schema.length}` : data.schema.length}</span>
          </div>
          <div className="wr-colsearch">
            <span className="wr-colsearch-icon">⌕</span>
            <input
              type="search"
              aria-label="Search dataset columns"
              placeholder="Search columns…"
              value={search}
              onChange={e => setSearch(e.target.value)}
            />
            {search && <button className="wr-colsearch-clear" type="button" aria-label="Clear column search" onClick={() => setSearch('')}>×</button>}
          </div>
          <div className="wr-collist">
            {filteredCols.length === 0 && <div className="wr-colsearch-empty" role="status">No columns match “{search}”.<button type="button" onClick={() => setSearch('')}>Show all columns</button></div>}
            {filteredCols.map(col => (
              <ColumnRow
                key={col.name}
                col={col}
                active={activeCol === col.name}
                onClick={() => { setActiveCol(col.name); goTab('Distributions') }}
              />
            ))}
          </div>
        </aside>

        <main className="wr-main">
          {onReparse && (
            <div className="wr-header-picker-wrap">
              <HeaderPicker
                rawRows={data.raw_rows || []}
                suggestion={data.header_suggestion}
                onReparse={onReparse}
                reparsing={reparsing}
              />
            </div>
          )}

          <div className="wr-tabs" data-tour="tabs" role="tablist" aria-label="Analysis views">
            {TABS.map((t, index) => (
              <button
                key={t}
                ref={element => { tabRefs.current[index] = element }}
                type="button"
                role="tab"
                id={`workspace-tab-${index}`}
                aria-selected={tab === t}
                aria-controls="workspace-tabpanel"
                tabIndex={tab === t ? 0 : -1}
                className={`wr-tab ${tab === t ? 'active' : ''}`}
                data-tour={`tab-${t.toLowerCase().replace(/\s+/g, '-')}`}
                onClick={() => goTab(t)}
                onKeyDown={event => handleTabKeyDown(event, index)}
              >{t}</button>
            ))}
          </div>

          <div className="wr-tab-content" id="workspace-tabpanel" role="tabpanel" aria-labelledby={`workspace-tab-${TABS.indexOf(tab)}`} tabIndex={0}>
            {['Overview', 'Distributions', 'Correlations'].includes(tab) && <AnalysisScope analysis={eda?.analysis} />}
            {edaRunning && eda && <div className="wr-analysis-progress" role="status" aria-live="polite">
              <span>{edaStage.label}</span>
              <div className="wr-progress-bar" role="progressbar" aria-label="Full dataset analysis" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(edaStage.progress * 100)}>
                <div className="wr-progress-fill" style={{ width: `${Math.round(edaStage.progress * 100)}%` }} />
              </div>
            </div>}
            {edaError && <div className="wr-analysis-error" role="alert">
              <span>We couldn’t finish the full analysis. Any results shown are partial. Retry without uploading your file again.</span>
              {edaErrorMessage && <span>{edaErrorMessage}</span>}
              <button type="button" className="wr-export-btn" onClick={() => refreshEda()}>Retry analysis</button>
            </div>}
            {edaLoading && tab !== 'Cleaning Report' && tab !== 'Feature Engineering' && tab !== 'Steps Applied' ? (
              <div className="wr-loading">
                <div className="wr-progress-bar">
                  <div className="wr-progress-fill" style={{ width: `${Math.round(edaStage.progress * 100)}%` }} />
                </div>
                <div className="wr-loading-stage">{edaStage.label}</div>
              </div>
            ) : (
              <Suspense fallback={<div className="wr-loading"><div className="wr-loading-stage">Loading…</div></div>}>
                <>
                  {tab === 'Overview' && <OverviewTab data={data} eda={eda} />}
                  {tab === 'Distributions' && <DistributionsTab data={data} eda={eda} activeCol={activeCol} setActiveCol={setActiveCol} />}
                  {tab === 'Correlations' && <CorrelationsTab eda={eda} />}
                  {tab === 'Target Analysis' && <TargetTab data={data} eda={eda} />}
                  {tab === 'Cleaning Report' && <CleaningTab data={data} onDataUpdate={handleDataUpdate} />}
                  {tab === 'Feature Engineering' && <FeatureEngineeringTab data={data} onDataUpdate={handleDataUpdate} />}
                  {tab === 'Steps Applied' && <StepsTab data={data} />}
                </>
              </Suspense>
            )}
          </div>
        </main>
      </div>

      {narrativeOpen && (
        <Suspense fallback={null}>
          <AINarrative datasetId={data.id} filename={data.filename} schema={data.schema || []} onClose={() => setNarrativeOpen(false)} />
        </Suspense>
      )}
    </div>
  )
}
