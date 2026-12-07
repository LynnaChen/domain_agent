import { useEffect, useState } from 'react'
import axios from 'axios'
import { Button, Modal, Space, Typography } from 'antd'

type Job = { id: string; status: string; phase: string; error?: string; delivery: { status: string; error?: string } }
type Result = { summary_markdown?: string; reason?: string; display_decision?: string; final_answers?: unknown[] }
const terminal = new Set(['completed', 'failed', 'interrupted'])
const deliveryLabels: Record<string, string> = {
  pending: '分析完成，等待保存', APPLIED: '分析完成，已保存', blocked: '分析完成，保存受阻',
  ARTICLE_CHANGED: '文章已变化，结果留存但未覆盖', HUMAN_DECISION_PRESERVED: '结果已留存，保留人工结论',
}

export default function ExpertAnalysis({ contentId, onSaved }: { contentId: number; onSaved: () => void }) {
  const key = `expert-v1-${contentId}`
  const [job, setJob] = useState<Job | null>(null)
  const [result, setResult] = useState<Result | null>(null)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [pollId, setPollId] = useState(() => localStorage.getItem(key + '-job'))

  useEffect(() => {
    let cancelled = false
    if (!pollId) axios.get(`/api/expert-agent/articles/${contentId}/results`).then(({ data }) => {
      if (!cancelled && data.length) { setJob(data[0]); setPollId(data[0].id) }
    }).catch(() => {})
    return () => { cancelled = true }
  }, [contentId, pollId])

  useEffect(() => {
    if (!pollId) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    let notified = false
    const poll = async () => {
      try {
        const { data } = await axios.get(`/api/expert-agent/jobs/${pollId}`)
        if (cancelled) return
        setJob(data); setError('')
        if (terminal.has(data.status)) {
          const response = await axios.get(`/api/expert-agent/jobs/${pollId}/result`)
          if (cancelled) return
          setResult(response.data.result)
          if (data.delivery.status === 'APPLIED' && !notified) { notified = true; onSaved() }
          if (data.status !== 'completed' || data.delivery.status !== 'pending') return
        }
      } catch { if (!cancelled) setError('服务暂时不可用，正在重试查询；不会重新分析。') }
      if (!cancelled) timer = setTimeout(poll, 2500)
    }
    poll()
    return () => { cancelled = true; clearTimeout(timer) }
    // onSaved is intentionally not a polling dependency: page refreshes must not restart polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pollId])

  const start = async () => {
    setSubmitting(true); setError('')
    let requestId = localStorage.getItem(key + '-request')
    if (!requestId || (job && terminal.has(job.status))) {
      requestId = crypto.randomUUID(); localStorage.setItem(key + '-request', requestId)
    }
    try {
      const { data } = await axios.post('/api/expert-agent/jobs', { content_id: contentId, request_id: requestId })
      setJob(data); setResult(null); localStorage.setItem(key + '-job', data.id); setPollId(data.id); setOpen(true)
    } catch { setError('提交失败：请检查服务配置或文章正文。重试提交会复用本次请求编号。'); setOpen(true) }
    finally { setSubmitting(false) }
  }
  const busy = submitting || !!(job && !terminal.has(job.status))
  const label = job?.status === 'completed' ? deliveryLabels[job.delivery.status] || job.delivery.status :
    job?.status === 'queued' ? '排队中' : job?.status === 'running' ? '分析中' : job?.status === 'interrupted' ? '分析中断' : job?.status === 'failed' ? '分析失败' : ''
  return <>
    <Space wrap>
      <Button size="small" loading={busy} onClick={start}>{job && terminal.has(job.status) ? '重新分析' : '专家分析'}</Button>
      {(job || error) && <Button size="small" onClick={() => setOpen(true)}>查看分析</Button>}
      {label && <Typography.Text type="secondary">{label}</Typography.Text>}
    </Space>
    <Modal title="专家分析" open={open} onCancel={() => setOpen(false)} footer={null} width={850}>
      <p>{label}</p><p>{error || job?.error}</p>
      {job?.status === 'completed' && ['pending', 'blocked'].includes(job.delivery.status) &&
        <Button onClick={async () => { await axios.post(`/api/expert-agent/jobs/${job.id}/retry-save`); setPollId(null); setTimeout(() => setPollId(job.id), 0) }}>重试保存（不重新分析）</Button>}
      <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{result?.summary_markdown || result?.reason || (result ? JSON.stringify(result, null, 2) : '结果尚未生成。')}</pre>
    </Modal>
  </>
}
