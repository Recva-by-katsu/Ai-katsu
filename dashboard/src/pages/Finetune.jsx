import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Finetune() {
  const [datasets, setDatasets] = useState([])
  const [jobs, setJobs] = useState([])
  const [name, setName] = useState('')
  const [msg, setMsg] = useState('')
  async function load() { setDatasets(await api('/v1/admin/finetune/datasets')); setJobs(await api('/v1/admin/finetune/jobs')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function create(e) {
    e.preventDefault()
    try { await api('/v1/admin/finetune/datasets', { method: 'POST', body: JSON.stringify({ name }) }); setName(''); load() } catch (err) { setMsg(err.message) }
  }
  return (
    <div>
      <h2>Fine-tuning</h2>
      {msg && <div>{msg}</div>}
      <div className="card">
        <p className="label">The 8GB CPU VPS never trains models. Datasets are validated/exported here; training runs on external GPU infra (LoRA/QLoRA).</p>
        <form onSubmit={create}><input value={name} onChange={e => setName(e.target.value)} placeholder="Dataset name" /><button className="btn">Create dataset</button></form>
      </div>
      <div className="card">
        <h3>Datasets</h3>
        <table><thead><tr><th>Name</th><th>Version</th><th>Rows</th><th>Status</th></tr></thead>
        <tbody>{datasets.map(d => <tr key={d.id}><td>{d.name}</td><td>{d.version}</td><td>{d.row_count}</td><td>{d.status}</td></tr>)}</tbody></table>
      </div>
      <div className="card">
        <h3>Training jobs</h3>
        <table><thead><tr><th>Name</th><th>Method</th><th>Base</th><th>Status</th></tr></thead>
        <tbody>{jobs.map(j => <tr key={j.id}><td>{j.name}</td><td>{j.method}</td><td>{j.base_model}</td><td>{j.status}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
