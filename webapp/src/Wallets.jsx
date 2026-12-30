import { useState } from "react";
import { api, usePoll } from "./api.js";
import { Confirm } from "./Account.jsx";

const num = (v, d = 2) => Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const qty = (v) => Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: v >= 1000 ? 2 : 8 });
const floor2 = (v) => Math.floor(v * 100 + 1e-6) / 100;
const toman = (v) => Math.round(v).toLocaleString("en-US");

const usdt = (v) => `${num(v)} USDT`;
const tmn = (v, rate) => `${toman(v * rate)} TMN`;
const DUST = 0.1;

const Both = ({ v, rate }) => (
  <div className="right nowrap"><b>{usdt(v)}</b>{rate > 0 && <small>{tmn(v, rate)}</small>}</div>
);

export function Wallets({ me, setMe, notify, rate }) {
  const q = usePoll("/account/wallet", 15000);
  const strategies = (me.strategies || []).filter((s) => s.qualified);
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState(strategies[0]?.name || "trend_ensemble");
  const [budget, setBudget] = useState(String(me.min_budget));
  const [edit, setEdit] = useState(null);
  const [ask, setAsk] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dust, setDust] = useState(false);
  const data = q.data;
  const wallets = data?.wallets || me.wallets || [];
  const live = me.mode === "live";
  const room = data?.unallocated != null ? floor2(data.unallocated) : null;
  const value = Number(budget);
  const tooMuch = room != null && value > room + 0.01;
  const picked = strategies.find((s) => s.name === strategy);
  const fx = data?.usdt_tmn || rate;
  const approx = (v) => fx > 0 && v > 0 && <small>≈ {tmn(v, fx)}</small>;
  const coins = data?.coins || [];
  const small = coins.filter((c) => c.asset !== "USDT" && c.price > 0 && c.value < DUST);
  const shown = dust ? coins : coins.filter((c) => !small.includes(c));
  const paper = live ? "" : " (paper)";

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
      {!data && <p className="muted pad">{q.error ? q.error.message : "Loading…"}</p>}
      {data && (
        <>
          <section className="card hero">
            <div className="between"><span className="muted">Total balance</span>{fx > 0 && <small>1 USDT = {tmn(1, fx)}</small>}</div>
            <div className="big">{num(data.total)} <span className="unit">USDT</span></div>
            {fx > 0 ? <div className="second">{tmn(data.total, fx)}</div> : <small>Toman rate is unavailable right now.</small>}
            <div className="split">
              <div><small>Allocated{paper}</small><b>{usdt(data.allocated)}</b>{fx > 0 && <small>{tmn(data.allocated, fx)}</small>}</div>
              {room != null && (
                <div><small>Not allocated{paper}</small><b>{usdt(room)}</b>{fx > 0 && <small>{tmn(room, fx)}</small>}</div>
              )}
            </div>
            {data.capped && <small className="cap">Not allocated shows what you can still give the bot. Its total limit is {num(data.limit, 0)} USDT.</small>}
          </section>
          <h3>Wallex wallet</h3>
          <section className="card list">
            {coins.length === 0 && <p className="muted">No coins in this Wallex account.</p>}
            {shown.map((c) => (
              <div className="row between" key={c.asset}>
                <div className="grow"><b>{c.asset}</b><small>{qty(c.free)} free{c.locked ? ` · ${qty(c.locked)} locked` : ""}</small></div>
                {c.price ? <Both v={c.value} rate={fx} /> : <b>–</b>}
              </div>
            ))}
            {small.length > 0 && (
              <button className="row link wide" aria-expanded={dust} onClick={() => setDust(!dust)}>
                {dust ? "Hide small balances" : `Show ${small.length} small ${small.length === 1 ? "balance" : "balances"}`}
              </button>
            )}
          </section>
        </>
      )}

      <h3>Trading wallets</h3>
      {wallets.map((w) => (
        <section className="card" key={w.id}>
          <div className="between">
            <div className="grow"><b>{w.name}</b><small>{w.title}</small></div>
            <Both v={w.budget} rate={fx} />
          </div>
          <small className="worth">{w.running ? `Worth now ${usdt(w.equity)}${fx > 0 ? ` · ${tmn(w.equity, fx)}` : ""}` : "Stopped"}</small>
          {edit?.id === w.id ? (
            <form onSubmit={async (e) => {
              e.preventDefault();
              if (await run(() => api(`/wallets/${w.id}`, { method: "POST", body: { budget: Number(edit.value) } }), "Wallet budget updated.")) setEdit(null);
            }}>
              <label className="field" style={{ marginTop: 14 }}>New budget (USDT)
                <input type="number" inputMode="decimal" min={me.min_budget} step="any" value={edit.value} autoFocus
                  onChange={(e) => setEdit({ id: w.id, value: e.target.value })} />
                {approx(Number(edit.value))}
                {room != null && <small>Up to {usdt(floor2(w.budget + room))}.</small>}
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
            {approx(value)}
            <small className={tooMuch ? "down" : ""}>
              {room != null && room < me.min_budget ? `Only ${usdt(room)} is left. A wallet needs at least ${me.min_budget} USDT.`
                : room != null ? `${me.min_budget} to ${usdt(room)} available. Each wallet trades only its own amount.`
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
