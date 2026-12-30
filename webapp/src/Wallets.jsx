import { useState } from "react";
import { api, usePoll } from "./api.js";

const num = (v, d = 2) => Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

export function Wallets({ me, setMe, notify }) {
  const q = usePoll("/account/wallet", 15000);
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState(me.strategies?.find((s) => s.qualified)?.name || "trend_ensemble");
  const [budget, setBudget] = useState(String(me.min_budget));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const data = q.data;
  const strategies = (me.strategies || []).filter((s) => s.qualified);

  const run = async (fn, ok) => {
    setBusy(true);
    setError("");
    try {
      setMe(await fn());
      await q.reload();
      if (ok) notify({ text: ok });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h3>Wallex wallet</h3>
      {!data && <p className="muted pad">{q.error ? q.error.message : "Loading…"}</p>}
      {data && (
        <section className="card list">
          {data.coins.length === 0 && <p className="muted">No coins in this Wallex account.</p>}
          {data.coins.map((c) => (
            <div className="row between" key={c.asset}>
              <div><b>{c.asset}</b><small>{num(c.free, c.asset === "USDT" ? 2 : 6)} free{c.locked ? ` · ${num(c.locked, 6)} locked` : ""}</small></div>
              <div className="right"><b>{num(c.value)} USDT</b><small>{c.asset === "USDT" ? "" : num(c.price)}</small></div>
            </div>
          ))}
          <div className="row between"><span className="muted">Allocated to strategies</span><span>{num(data.allocated)} USDT</span></div>
          {data.unallocated != null && (
            <div className="row between"><span className="muted">Available to allocate</span><span>{num(data.unallocated)} USDT</span></div>
          )}
        </section>
      )}

      <h3>Trading wallets</h3>
      {(data?.wallets || me.wallets || []).map((w) => (
        <section className="card" key={w.id}>
          <div className="between">
            <div><b>{w.name}</b><small>{w.title}</small></div>
            <div className="right"><b>{num(w.budget)} USDT</b><small>{w.running ? `${num(w.equity)} equity` : "Stopped"}</small></div>
          </div>
          <div className="actions">
            <button className="mini" disabled={busy} onClick={() => {
              const next = window.prompt(`New budget for ${w.name}`, String(w.budget));
              if (next) run(() => api(`/wallets/${w.id}`, { method: "POST", body: { budget: Number(next) } }), "Wallet budget updated.");
            }}>Change budget</button>
            {(data?.wallets || me.wallets || []).length > 1 && (
              <button className="mini danger" disabled={busy}
                onClick={() => run(() => api(`/wallets/${w.id}`, { method: "DELETE" }), "Wallet removed.")}>Remove</button>
            )}
          </div>
        </section>
      ))}

      <h3>New trading wallet</h3>
      <form className="card" onSubmit={(e) => {
        e.preventDefault();
        run(() => api("/wallets", { method: "POST", body: { name, strategy, budget: Number(budget) } }), "Trading wallet created.");
      }}>
        <label className="field">Name
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} placeholder="Breakout" />
        </label>
        <label className="field">Strategy
          <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
            {strategies.map((s) => <option key={s.name} value={s.name}>{s.title}</option>)}
          </select>
        </label>
        <label className="field">Allocation (USDT)
          <input type="number" inputMode="decimal" min={me.min_budget} step="any" value={budget}
            onChange={(e) => setBudget(e.target.value)} />
          <small>Taken from the unallocated balance. Each wallet trades only its own amount.</small>
        </label>
        {error && <div className="banner bad">{error}</div>}
        <button className="btn primary" disabled={busy || Number(budget) < me.min_budget}>{busy ? "Saving…" : "Create wallet"}</button>
      </form>
    </>
  );
}
