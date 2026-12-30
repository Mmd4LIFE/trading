import { useState } from "react";
import { api, usePoll } from "./api.js";
import { Confirm } from "./Account.jsx";

const num = (v, d = 2) => Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const qty = (v) => Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: v >= 1000 ? 2 : 8 });
const floor2 = (v) => Math.floor(v * 100 + 1e-6) / 100;

export function Wallets({ me, setMe, notify }) {
  const q = usePoll("/account/wallet", 15000);
  const strategies = (me.strategies || []).filter((s) => s.qualified);
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState(strategies[0]?.name || "trend_ensemble");
  const [budget, setBudget] = useState(String(me.min_budget));
  const [edit, setEdit] = useState(null);
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const data = q.data;
  const wallets = data?.wallets || me.wallets || [];
  const live = me.mode === "live";
  const room = data?.unallocated != null ? floor2(data.unallocated) : null;
  const value = Number(budget);
  const tooMuch = room != null && value > room + 0.01;
  const picked = strategies.find((s) => s.name === strategy);

  const apply = async (fn, ok) => {
    setMe(await fn());
    await q.reload();
    notify({ text: ok });
  };
  const run = async (fn, ok) => {
    setBusy(true);
    setError("");
    try {
      await apply(fn, ok);
      return true;
    } catch (e) {
      setError(e.message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const create = async () => {
    await apply(() => api("/wallets", { method: "POST", body: { name: name.trim() || picked?.title || "", strategy, budget: value } }),
      "Trading wallet created.");
    setName("");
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
              <div><b>{c.asset}</b><small>{qty(c.free)} free{c.locked ? ` · ${qty(c.locked)} locked` : ""}</small></div>
              <div className="right"><b>{c.price ? `${num(c.value)} USDT` : "–"}</b></div>
            </div>
          ))}
          <div className="row between"><span className="muted">Allocated to strategies</span><span>{num(data.allocated)} USDT</span></div>
          {room != null && (
            <div className="row between"><span className="muted">Available to allocate</span><b>{num(room)} USDT</b></div>
          )}
        </section>
      )}

      <h3>Trading wallets</h3>
      {wallets.map((w) => (
        <section className="card" key={w.id}>
          <div className="between">
            <div><b>{w.name}</b><small>{w.title}</small></div>
            <div className="right"><b>{num(w.budget)} USDT</b><small>{w.running ? `${num(w.equity)} equity` : "Stopped"}</small></div>
          </div>
          {edit?.id === w.id ? (
            <form onSubmit={async (e) => {
              e.preventDefault();
              if (await run(() => api(`/wallets/${w.id}`, { method: "POST", body: { budget: Number(edit.value) } }), "Wallet budget updated.")) setEdit(null);
            }}>
              <label className="field" style={{ marginTop: 14 }}>New budget (USDT)
                <input type="number" inputMode="decimal" min={me.min_budget} step="any" value={edit.value} autoFocus
                  onChange={(e) => setEdit({ id: w.id, value: e.target.value })} />
                {room != null && <small>Up to {num(floor2(w.budget + room))} USDT.</small>}
              </label>
              {error && <div className="banner bad" role="alert">{error}</div>}
              <button className="btn primary" disabled={busy || Number(edit.value) < me.min_budget || Number(edit.value) === w.budget}>
                {busy ? "Saving…" : "Save budget"}
              </button>
              <button type="button" className="btn" disabled={busy} onClick={() => { setEdit(null); setError(""); }}>Cancel</button>
            </form>
          ) : (
            <div className="actions">
              <button className="mini" disabled={busy} onClick={() => { setError(""); setEdit({ id: w.id, value: String(w.budget) }); }}>Change budget</button>
              {wallets.length > 1 && <button className="mini danger" disabled={busy} onClick={() => setAsk({ remove: w })}>Remove</button>}
            </div>
          )}
        </section>
      ))}

      <h3>New trading wallet</h3>
      {wallets.length >= 5 ? <div className="card muted">You have 5 trading wallets, the maximum.</div> : (
        <form className="card" onSubmit={(e) => {
          e.preventDefault();
          setEdit(null);
          setError("");
          if (live) setAsk({ create: true });
          else run(async () => {
            const next = await api("/wallets", { method: "POST", body: { name: name.trim() || picked?.title || "", strategy, budget: value } });
            setName("");
            return next;
          }, "Trading wallet created.");
        }}>
          <label className="field">Strategy
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
              {strategies.map((s) => <option key={s.name} value={s.name}>{s.title}</option>)}
            </select>
            {picked && <small>{picked.description}</small>}
          </label>
          <label className="field">Name
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} placeholder={picked?.title} />
          </label>
          <label className="field">Allocation (USDT)
            <input type="number" inputMode="decimal" min={me.min_budget} step="any" value={budget} aria-invalid={tooMuch}
              onChange={(e) => setBudget(e.target.value)} />
            <small className={tooMuch ? "down" : ""}>
              {room != null && room < me.min_budget ? `Only ${num(room)} USDT is left. A wallet needs at least ${me.min_budget}.`
                : room != null ? `${me.min_budget} to ${num(room)} USDT available. Each wallet trades only its own amount.`
                : "Each wallet trades only its own amount."}
            </small>
          </label>
          {room != null && room >= me.min_budget && (
            <button type="button" className="link" onClick={() => setBudget(String(room))}>Use all remaining</button>
          )}
          {error && !edit && <div className="banner bad" role="alert">{error}</div>}
          <button className="btn primary" disabled={busy || !(value >= me.min_budget) || tooMuch}>{busy && !edit ? "Saving…" : "Create wallet"}</button>
        </form>
      )}

      {ask?.create && (
        <Confirm title="Start this live wallet?" label="Confirm: start live wallet" onConfirm={create} onClose={() => setAsk(null)}
          text={`${picked?.title} will start trading up to ${num(value)} USDT of real money right away. You can lose money.`} />
      )}
      {ask?.remove && (
        <Confirm danger title={`Remove ${ask.remove.name}?`} label="Confirm: remove wallet" onClose={() => setAsk(null)}
          text={live ? "This wallet stops and its budget becomes available again. Its positions must be closed first."
            : "This wallet stops and its paper trading history is deleted."}
          onConfirm={() => apply(() => api(`/wallets/${ask.remove.id}`, { method: "DELETE" }), "Wallet removed.")} />
      )}
    </>
  );
}
