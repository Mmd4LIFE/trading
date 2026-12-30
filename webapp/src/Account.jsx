import { useCallback, useEffect, useState } from "react";
import { api, usePoll } from "./api.js";

const num = (v) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const act = async (fn) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, act, setError };
}

const ErrorBox = ({ text }) => (text ? <div className="banner bad" role="alert">{text}</div> : null);

export function Confirm({ title, text, label, danger, onConfirm, onClose }) {
  const { busy, error, act } = useAction();
  return (
    <div className="overlay" onClick={() => !busy && onClose()}>
      <div className="sheet" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <p className="muted">{text}</p>
        <ErrorBox text={error} />
        <div className="stack">
          <button className={`btn ${danger ? "danger solid" : "primary"}`} disabled={busy}
            onClick={() => act(async () => { await onConfirm(); onClose(); })}>
            {busy ? "Working…" : label}
          </button>
          <button className="btn" disabled={busy} onClick={onClose}>Go back</button>
        </div>
      </div>
    </div>
  );
}

export function Gate({ me, setMe, reload }) {
  const [code, setCode] = useState("");
  const { busy, error, act } = useAction();
  const post = (path, body) => act(async () => setMe(await api(path, { method: "POST", body })));

  if (me.needs_owner)
    return (
      <div className="setup">
        <h2>Set up your bot</h2>
        <p className="muted">Enter the one-time setup code from the server to link this bot to your Telegram account.</p>
        <form className="card" onSubmit={(e) => { e.preventDefault(); post("/claim", { code: code.trim() }); }}>
          <label className="field">Setup code
            <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" autoCapitalize="off" spellCheck="false" />
          </label>
          <ErrorBox text={error} />
          <button className="btn primary" disabled={busy || !code.trim()}>{busy ? "Checking…" : "Become owner"}</button>
        </form>
      </div>
    );
  if (me.access === "rejected")
    return <div className="center"><h2>Access denied</h2><p>The owner hasn't given you access to this bot.</p></div>;
  if (me.access === "pending")
    return (
      <div className="center">
        <h2>Waiting for approval</h2>
        <p>The owner has your request. The bot will message you once you're approved.</p>
        <button className="btn" onClick={reload}>Check again</button>
      </div>
    );
  return (
    <div className="center">
      <h2>This bot is private</h2>
      <p>Ask the owner for access. Once approved, you can connect your own Wallex account.</p>
      <ErrorBox text={error} />
      <button className="btn primary" disabled={busy} onClick={() => post("/access")}>{busy ? "Sending…" : "Request access"}</button>
    </div>
  );
}

function KeyForm({ me, onDone, onCancel }) {
  const [key, setKey] = useState("");
  const [expires, setExpires] = useState("");
  const [show, setShow] = useState(false);
  const { busy, error, act } = useAction();
  const submit = (e) => {
    e.preventDefault();
    act(async () => {
      const next = await api("/account/key", { method: "POST", body: { api_key: key.trim(), expires } });
      setKey("");
      onDone(next);
    });
  };
  return (
    <form className="card" onSubmit={submit}>
      <ul className="tips">
        <li>Create a key in Wallex with read and trade permissions only. Leave withdrawals off.</li>
        {me.server_ip && <li>If you restrict the key by IP, allow <code>{me.server_ip}</code>.</li>}
        <li>The key is stored encrypted and linked to your Telegram account.</li>
      </ul>
      <label className="field">Wallex API key
        <span className="with-btn">
          <input type={show ? "text" : "password"} value={key} onChange={(e) => setKey(e.target.value)}
            autoComplete="off" autoCapitalize="off" autoCorrect="off" spellCheck="false" maxLength={300} />
          <button type="button" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
        </span>
      </label>
      <label className="field">Expiry date <small>Optional. The bot reminds you a week before.</small>
        <input type="date" value={expires} min={new Date(Date.now() + 864e5).toISOString().slice(0, 10)}
          onChange={(e) => setExpires(e.target.value)} />
      </label>
      <ErrorBox text={error} />
      <button className="btn primary" disabled={busy || key.trim().length < 16}>{busy ? "Checking with Wallex…" : "Connect key"}</button>
      {onCancel && <button type="button" className="btn" disabled={busy} onClick={onCancel}>Cancel</button>}
    </form>
  );
}

function TradingForm({ me, onDone, onCancel }) {
  const [mode, setMode] = useState(me.mode || me.default_mode);
  const [budget, setBudget] = useState(String(me.budget || me.default_budget));
  const [balance, setBalance] = useState({ value: null, error: "" });
  const [ask, setAsk] = useState(false);
  const { busy, error, act } = useAction();

  const load = useCallback(() => {
    setBalance({ value: null, error: "" });
    api("/account/balance").then((d) => setBalance({ value: d.available, error: "" }),
      (e) => setBalance({ value: null, error: e.message }));
  }, []);
  useEffect(load, [load]);

  const live = mode === "live";
  const max = live ? me.max_live_budget : me.max_paper_budget;
  const value = Number(budget);
  const inRange = budget !== "" && value >= me.min_budget && value <= max;
  const fresh = me.mode !== mode;
  const short = live && fresh && balance.value != null && value > balance.value + 0.01;
  const unchanged = !fresh && value === me.budget && me.running;

  const save = async () =>
    onDone(await api("/account/trading", { method: "POST", body: { mode, budget: value, confirm_live: live } }));
  const submit = (e) => {
    e.preventDefault();
    if (live) setAsk(true);
    else act(save);
  };
  const label = !fresh && me.running ? "Save budget" : live ? "Start live trading" : "Start paper trading";

  return (
    <>
      <form className="card" onSubmit={submit}>
        <div className="seg" role="group" aria-label="Trading mode">
          {me.live_enabled && (
            <button type="button" className={live ? "on" : ""} aria-pressed={live} onClick={() => setMode("live")}>Live</button>
          )}
          <button type="button" className={!live ? "on" : ""} aria-pressed={!live} onClick={() => setMode("paper")}>Paper</button>
        </div>
        <p className="muted note">
          {live ? "The bot trades real money in your Wallex account." : "The bot simulates trades with virtual money."}
        </p>
        <label className="field">Budget (USDT)
          <input type="number" inputMode="decimal" step="any" min={me.min_budget} max={max} value={budget}
            aria-invalid={!inRange || short} onChange={(e) => setBudget(e.target.value)} />
          <small className={inRange ? "" : "down"}>From {me.min_budget} to {max.toLocaleString("en-US")} USDT. The bot only uses this amount.</small>
        </label>
        {live && (
          <p className={short || balance.error ? "down note" : "muted note"}>
            {balance.error ? <>{balance.error} <button type="button" className="link" onClick={load}>Retry</button></>
              : balance.value == null ? "Checking your Wallex balance…"
              : `${num(balance.value)} USDT available on Wallex.${short ? " Lower the budget or add funds." : ""}`}
            {short && <> <button type="button" className="link" onClick={load}>Refresh</button></>}
          </p>
        )}
        <ErrorBox text={error} />
        <button className="btn primary" disabled={busy || !inRange || short || unchanged}>{busy ? "Working…" : label}</button>
        {onCancel && <button type="button" className="btn" disabled={busy} onClick={onCancel}>Cancel</button>}
      </form>
      {ask && (
        <Confirm title={fresh ? "Trade with real money?" : "Change live budget?"}
          text={fresh
            ? `The bot will start trading up to ${num(value)} USDT from your Wallex account right away. You can lose money.`
            : `The bot's live budget will change from ${num(me.budget)} to ${num(value)} USDT.`}
          label={fresh ? "Confirm: start live trading" : "Confirm change"} onConfirm={save} onClose={() => setAsk(false)} />
      )}
    </>
  );
}

export function Setup({ me, setMe, reload }) {
  const [replacing, setReplacing] = useState(false);
  return (
    <div className="setup">
      {!me.connected ? (
        <>
          <small>Step 1 of 2</small>
          <h2>Connect your Wallex account</h2>
          <KeyForm me={me} onDone={setMe} />
        </>
      ) : (
        <>
          <small>Step 2 of 2</small>
          <h2>Choose how to trade</h2>
          <p className="muted">
            API key ending in <b>{me.key_hint}</b> is connected.{" "}
            {!replacing && <button className="link" onClick={() => setReplacing(true)}>Change</button>}
          </p>
          {replacing ? <KeyForm me={me} onDone={(m) => { setMe(m); setReplacing(false); }} onCancel={() => setReplacing(false)} />
            : <TradingForm me={me} onDone={setMe} />}
        </>
      )}
      {me.role === "owner" && <Users onChange={reload} />}
    </div>
  );
}

function Users({ onChange }) {
  const q = usePoll("/admin/users", 15000);
  const [ask, setAsk] = useState(null);
  const { busy, error, act } = useAction();
  const decide = async (u, approve) => {
    await api(`/admin/users/${u.id}`, { method: "POST", body: { approve } });
    await q.reload();
    onChange();
  };
  const members = (q.data?.users || []).filter((u) => u.role !== "owner")
    .sort((a, b) => (b.access === "pending") - (a.access === "pending"));
  return (
    <>
      <h3>People with access</h3>
      <ErrorBox text={error} />
      <section className="card list">
        {!q.data && <p className="muted">{q.error ? q.error.message : "Loading…"}</p>}
        {q.data && !members.length && <p className="muted">Only you. Others can request access by opening the bot.</p>}
        {members.map((u) => (
          <div className="row" key={u.id}>
            <div className="between">
              <div><b>{u.name || u.id}</b><small>{u.username && `@${u.username} · `}ID {u.id}</small></div>
              <span className={`pill ${u.access}`}>{u.access}</span>
            </div>
            {u.access === "approved" && (
              <small>{u.mode ? `${u.mode === "live" ? "Live" : "Paper"} trading` : u.connected ? "Key connected" : "Not set up yet"}</small>
            )}
            <div className="actions">
              {u.access !== "approved" && (
                <button className="mini primary" disabled={busy} onClick={() => act(() => decide(u, true))}>Approve</button>
              )}
              {u.access === "pending" && (
                <button className="mini" disabled={busy} onClick={() => act(() => decide(u, false))}>Reject</button>
              )}
              {u.access === "approved" && <button className="mini danger" onClick={() => setAsk(u)}>Remove access</button>}
            </div>
          </div>
        ))}
      </section>
      {ask && (
        <Confirm danger title={`Remove ${ask.name || ask.id}?`} label="Confirm: remove access"
          text={ask.mode === "live"
            ? "Their live bot stops immediately. Any coins it bought stay in their Wallex account and the bot no longer manages them."
            : "Their bot stops and they can no longer open the app."}
          onConfirm={() => decide(ask, false)} onClose={() => setAsk(null)} />
      )}
    </>
  );
}

export function Account({ me, setMe, reload, notify }) {
  const [edit, setEdit] = useState(null);
  const [ask, setAsk] = useState(false);
  useEffect(() => { reload(); }, [reload]);
  const done = (text) => (m) => { setMe(m); setEdit(null); notify({ text }); };
  const abandon = me.can_abandon;
  return (
    <>
      <h3>Account</h3>
      <section className="card list">
        <div className="row between"><span className="muted">Telegram</span><span className="right">{me.name}<small>ID {me.id}</small></span></div>
        <div className="row between"><span className="muted">Wallex API key</span>
          <span className="right">•••• {me.key_hint}{me.key_expires && <small>Expires {me.key_expires}</small>}</span></div>
        <div className="row between"><span className="muted">Trading</span><span>{me.mode === "live" ? "Live" : "Paper"} · {num(me.budget)} USDT</span></div>
      </section>
      {edit === "key" && <KeyForm me={me} onDone={done("API key updated.")} onCancel={() => setEdit(null)} />}
      {edit === "trading" && <TradingForm me={me} onDone={done("Trading settings saved.")} onCancel={() => setEdit(null)} />}
      {!edit && (
        <div className="stack">
          <button className="btn" onClick={() => setEdit("trading")}>Change budget or mode</button>
          <button className="btn" onClick={() => setEdit("key")}>Replace API key</button>
          <button className="btn danger" onClick={() => setAsk(true)}>Disconnect API key</button>
        </div>
      )}
      {me.role === "owner" && <Users onChange={reload} />}
      {ask && (
        <Confirm danger title="Disconnect API key?" label="Confirm: disconnect"
          text={abandon
            ? "The bot's records don't match your Wallex account. Disconnecting discards those records. Coins and any open orders stay on Wallex, so check them there."
            : "Your API key is deleted from the server and the bot stops. Live positions must be closed first."}
          onConfirm={async () => setMe(await api(`/account/key${abandon ? "?force=true" : ""}`, { method: "DELETE" }))}
          onClose={() => setAsk(false)} />
      )}
    </>
  );
}
