import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { aiApi } from '@/services/api'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts'
import { Activity, Play, CheckCircle2, AlertTriangle } from 'lucide-react'
import toast from 'react-hot-toast'

export default function EvalsPage() {
  const queryClient = useQueryClient()
  const { data: evalRuns = [], isLoading } = useQuery({
    queryKey: ['ai-evals'],
    queryFn: aiApi.evals,
  })

  const runEval = useMutation({
    mutationFn: aiApi.runEval,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['ai-evals'] })
      toast.success('Golden eval run completed')
    },
    onError: () => {
      toast.error('Failed to run evaluation')
    },
  })

  const latest = evalRuns.length > 0 ? evalRuns[evalRuns.length - 1] : null
  const chartData = evalRuns.map((r, idx) => ({
    run: `#${idx + 1}`,
    date: new Date(r.created_at).toLocaleDateString(),
    Faithfulness: Math.round(r.faithfulness * 100),
    'Answer Relevance': Math.round(r.answer_relevance * 100),
    'Context Precision': Math.round(r.context_precision * 100),
  }))

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-8 py-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-display font-bold text-ash-100 [html:not(.dark)_&]:text-[#1E1916] flex items-center gap-2.5">
            <Activity className="text-magma" size={22} />
            RAG Quality & Citation Evals
          </h1>
          <p className="text-xs font-mono text-ash-500 mt-1">
            Faithfulness, answer relevance, and context precision tracked across golden-set runs
          </p>
        </div>

        <button
          onClick={() => runEval.mutate()}
          disabled={runEval.isPending}
          className="btn-primary text-xs font-mono gap-2"
        >
          <Play size={14} />
          {runEval.isPending ? 'RUNNING EVAL...' : 'RUN GOLDEN EVAL'}
        </button>
      </div>

      {latest && (
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
          <MetricCard label="Faithfulness" value={`${Math.round(latest.faithfulness * 100)}%`} />
          <MetricCard label="Answer Relevance" value={`${Math.round(latest.answer_relevance * 100)}%`} />
          <MetricCard label="Context Precision" value={`${Math.round(latest.context_precision * 100)}%`} />
          <div className="card p-4 border-obsidian-750 flex items-center justify-between">
            <div>
              <p className="text-[10px] font-mono uppercase text-ash-500">CI Golden Gate</p>
              <p className="text-lg font-display font-bold text-ash-100 mt-1">
                {latest.passed_gate ? 'PASSED' : 'FAILED'}
              </p>
            </div>
            {latest.passed_gate ? (
              <CheckCircle2 className="text-emerald-400" size={24} />
            ) : (
              <AlertTriangle className="text-amber-400" size={24} />
            )}
          </div>
        </div>
      )}

      <div className="card p-6 border-obsidian-750">
        <h2 className="text-sm font-mono uppercase tracking-wider text-ash-300 mb-4">
          Metrics Over Time (%)
        </h2>
        {isLoading ? (
          <div className="h-72 flex items-center justify-center text-xs font-mono text-ash-500">
            Loading evaluation history...
          </div>
        ) : chartData.length === 0 ? (
          <div className="h-72 flex flex-col items-center justify-center text-xs font-mono text-ash-500 gap-2">
            <p>No evaluation runs recorded yet.</p>
            <p className="text-ash-600">Click "RUN GOLDEN EVAL" to record the baseline.</p>
          </div>
        ) : (
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#2D2622" />
                <XAxis dataKey="run" stroke="#9A8F87" fontSize={11} />
                <YAxis domain={[0, 100]} stroke="#9A8F87" fontSize={11} />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey="Faithfulness" stroke="#27C974" strokeWidth={2} />
                <Line type="monotone" dataKey="Answer Relevance" stroke="#FF5722" strokeWidth={2} />
                <Line type="monotone" dataKey="Context Precision" stroke="#3B82F6" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  )
}

function MetricCard({ label, value }) {
  return (
    <div className="card p-4 border-obsidian-750">
      <p className="text-[10px] font-mono uppercase text-ash-500">{label}</p>
      <p className="text-2xl font-display font-bold text-ash-100 mt-1 [html:not(.dark)_&]:text-[#1E1916]">
        {value}
      </p>
    </div>
  )
}
