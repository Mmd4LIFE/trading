import { useEffect, useRef, useState } from "react";
import { api, tg, usePoll } from "./api.js";
import { Account, Confirm, Gate, Setup } from "./Account.jsx";
import { Wallets } from "./Wallets.jsx";

const num = (v, d = 2) => v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
const money = (v) => {
  const d = v !== 0 && Math.abs(v) < 0.1 ? 3 : 2;
  return `${sign(Number(v.toFixed(d)))}${num(Math.abs(v), d)}`;
};
const pct = (v, d = 1) => (v == null ? "–" : `${num(v * 100, d)}%`);
const spct = (v, d = 2) => (v == null ? "–" : `${sign(Number((v * 100).toFixed(d)))}${num(Math.abs(v * 100), d)}%`);
const tone = (v) => (Math.abs(v) < 0.0005 ? "" : v > 0 ? "up" : "down");
const px = (v) => (v >= 1 || !v ? num(v) : v.toLocaleString("en-US", { maximumSignificantDigits: 4 }));
const coin = (s) => s.replace(/USDT$/, "");
const when = (t) =>
  new Date(t * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const toman = (v) => Math.round(v).toLocaleString("en-US");

function moneyView(unit, rate) {
  const tmn = unit === "TMN" && rate > 0;
  const scale = tmn ? rate : 1;
  const unitName = tmn ? "TMN" : "USDT";
  return {
    unit: unitName,
    rate: tmn ? rate : 0,
    plain: (v) => (tmn ? toman(v * scale) : num(v)),
    signed: (v) => {
      const x = v * scale;
      if (!tmn) return money(v);
      const d = Math.round(x);
      return `${sign(d)}${toman(Math.abs(d))}`;
    },
  };
}

function QuoteToggle({ unit, setUnit, rate }) {
  if (!(rate > 0)) return null;
  return (
    <div className="quote">
      <div className="seg" role="group" aria-label="Display currency">
        {["USDT", "TMN"].map((u) => (
          <button key={u} type="button" className={unit === u ? "on" : ""} aria-pressed={unit === u}
            onClick={() => setUnit(u)}>{u}</button>
        ))}
      </div>
      <small>1 USDT = {toman(rate)} TMN</small>
    </div>
  );
}

const TABS = [
  ["home", "Overview", "M3 13h8V3H3zm10 8h8V11h-8zM3 21h8v-6H3zm10-18v6h8V3z"],
  ["positions", "Positions", "M4 19V9m6 10V5m6 14v-7m4 7H2"],
  ["history", "History", "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z"],
  ["bot", "Bot", "M5 8h14v11H5zM12 8V4M9 13v1m6-1v1M2 13v2m20-2v2"],
  ["wallets", "Wallets", "M4 7h16v10H4zm0 0l3-3h10l3 3"],
  ["account", "Account", "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM4 21a8 8 0 0 1 16 0"],
];

export default function App() {
  const session = usePoll("/me", 15000);
  const { data: me, error, set: setMe, reload } = session;
  if (error?.status === 401) return <Center title="Access denied" text={error.message} />;
  if (!me) return error ? <Center title="Can't reach the bot" text={error.message} /> : <Center text="Loading…" />;
  if (me.access !== "approved") return <Gate me={me} setMe={setMe} reload={reload} />;
  if (!me.running) return <Setup me={me} setMe={setMe} reload={reload} />;
  return <Dashboard key={me.mode} me={me} setMe={setMe} reload={reload} />;
}

function Dashboard({ me, setMe, reload }) {
  const [tab, setTab] = useState("home");
  const [toast, setToast] = useState(null);
  const [focus, setFocus] = useState(null);
  const [unit, setUnit] = useState(() => {
    try { return localStorage.getItem("quote") === "TMN" ? "TMN" : "USDT"; } catch { return "USDT"; }
  });
  const chooseUnit = (next) => {
    setUnit(next);
    try { localStorage.setItem("quote", next); } catch { /* private mode */ }
  };
  const all = usePoll("/overview");
  const o = all.data;

  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(id);
  }, [toast]);

  const gone = [403, 412].includes(all.error?.status);
  useEffect(() => {
    if (gone) reload();
  }, [gone, reload]);

  const go = (id, wallet = null) => { setTab(id); setFocus(wallet); window.scrollTo(0, 0); };
  const changed = (next) => { setMe(next); all.reload(); };

  if (all.error?.status === 401) return <Center title="Access denied" text={all.error.message} />;
  if (!o) return all.error ? <Center title="Can't reach the bot" text={all.error.message} /> : <Center text="Loading…" />;
  const many = o.wallets.length > 1;

  return (
    <div className="app">
      <header>
        <span className={`badge ${o.mode}`}>{o.mode === "live" ? "Live" : "Paper"}</span>
        {many && o.running < o.wallets.length
          ? <span className={`status plain ${o.status}`}>{o.running} of {o.wallets.length} running</span>
          : <span className={`status ${o.status}`}>{o.status}</span>}
      </header>
      {all.error && <div className="banner warn">Connection lost. Showing the last known data.</div>}
      {o.wallets.map((w) => <Alerts key={w.id} s={w} name={many ? w.name : ""} quiet={tab === "bot"} />)}
      {me.pending > 0 && tab !== "account" && (
        <button className="banner info" onClick={() => setTab("account")}>
          {me.pending === 1 ? "1 person is" : `${me.pending} people are`} waiting for access. Review
        </button>
      )}
      <main>
        {tab === "home" && <Home s={o} unit={unit} setUnit={chooseUnit} onOpen={(id) => go("bot", id)} />}
        {tab === "positions" && <Positions wallets={o.wallets} />}
        {tab === "history" && <History s={o} />}
        {tab === "bot" && <Bot s={o} focus={focus} refresh={all.reload} notify={setToast} />}
        {tab === "wallets" && <Wallets me={me} setMe={changed} notify={setToast} rate={o.usdt_tmn} />}
        {tab === "account" && <Account me={me} setMe={changed} reload={reload} notify={setToast} />}
      </main>
      {toast && (
        <div className={`toast ${toast.bad ? "bad" : ""}`} role="status" onClick={() => setToast(null)}>
          {toast.text}
        </div>
      )}
      <nav>
        {TABS.map(([id, label, d]) => (
          <button key={id} className={tab === id ? "on" : ""} aria-current={tab === id ? "page" : undefined}
            onClick={() => go(id)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d={d} /></svg>
            {label}
            {id === "account" && me.pending > 0 && <i className="count">{me.pending}</i>}
          </button>
        ))}
      </nav>
    </div>
  );
}

function Alerts({ s, name, quiet }) {
  const pre = name ? `${name}: ` : "";
  return (
    <>
      {!s.healthy && <div className="banner warn">{pre}{s.error ? `Engine problem: ${s.error}` : "Waiting for market data…"}</div>}
      {!quiet && s.status !== "running" && (s.status_reason || name) && (
        <div className={`banner ${s.status === "halted" ? "bad" : "warn"}`}>
          {pre}{s.status_reason || s.status}
        </div>
      )}
      {s.buys_blocked && <div className="banner warn">{pre}Daily loss limit reached. Buying resumes tomorrow (UTC).</div>}
    </>
  );
}

const Center = ({ title, text }) => (
  <div className="center">{title && <h2>{title}</h2>}<p>{text}</p></div>
);
const Stat = ({ label, value, cls = "" }) => (
  <div className="stat"><span>{label}</span><b className={cls}>{value}</b></div>
);
const Loading = ({ q }) => <p className="muted pad">{q.error ? q.error.message : "Loading…"}</p>;

function Chart({ points, label, format = num }) {
  const [hover, setHover] = useState(null);
  if (points.length < 2) return <p className="muted chart-empty">The chart fills in as the bot runs.</p>;
  const W = 340, H = 140;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = xs[0], x1 = xs[xs.length - 1];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const padY = Math.max((hi - lo) * 0.1, hi * 0.002);
  lo -= padY; hi += padY;
  const X = (x) => ((x - x0) / (x1 - x0 || 1)) * W;
  const Y = (y) => H - ((y - lo) / (hi - lo)) * H;
  const line = points.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  const color = tone(ys[ys.length - 1] - ys[0]) === "down" ? "var(--down)" : "var(--up)";
  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const t = x0 + ((e.clientX - r.left) / r.width) * (x1 - x0);
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(p[0] - t) < Math.abs(points[best][0] - t)) best = i; });
    setHover(best);
  };
  const h = hover != null && points[hover];
  return (
    <div className="chart">
      <div className="chart-tip">{h ? `${format(h[1])} · ${label(h[0])}` : "\u00a0"}</div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="Equity chart"
        onPointerMove={move} onPointerDown={move} onPointerLeave={() => setHover(null)}>
        <path d={`${line}L${W},${H}L0,${H}Z`} fill={color} opacity="0.12" />
        <path d={line} fill="none" stroke={color} strokeWidth="2" vectorEffect="non-scaling-stroke" />
        {h && <line x1={X(h[0])} x2={X(h[0])} y1="0" y2={H} stroke="var(--muted)" vectorEffect="non-scaling-stroke" />}
      </svg>
      <div className="axis"><span>{label(x0)}</span><span>{label(x1)}</span></div>
    </div>
  );
}

function Home({ s, unit, setUnit, onOpen }) {
  const [range, setRange] = useState("7d");
  const eq = usePoll(`/overview/equity?range=${range}`, 30000);
  const many = s.wallets.length > 1;
  const fx = moneyView(unit, s.usdt_tmn);
  const seen = useRef(s.budget);
  useEffect(() => {
    if (seen.current !== s.budget) { seen.current = s.budget; eq.reload(); }
  }, [s.budget]);
  const points = eq.data && (fx.rate ? eq.data.points.map(([t, v]) => [t, v * fx.rate]) : eq.data.points);
  return (
    <>
      <section className="card hero">
        <QuoteToggle unit={unit} setUnit={setUnit} rate={s.usdt_tmn} />
        <span className="muted">{many ? `Total equity, ${s.wallets.length} wallets (${fx.unit})` : `Equity (${fx.unit})`}</span>
        <div className={`big ${fx.rate ? "tmn" : ""}`}>{fx.plain(s.equity)}</div>
        <div className={tone(s.pnl)}>{fx.signed(s.pnl)} ({spct(s.pnl_pct)}) all time</div>
        {points ? <Chart points={points} label={when} format={(v) => `${fx.plain(fx.rate ? v / fx.rate : v)} ${fx.unit}`} /> : <Loading q={eq} />}
        <div className="seg">
          {["1d", "7d", "30d", "all"].map((r) => (
            <button key={r} className={r === range ? "on" : ""} onClick={() => setRange(r)}>{r}</button>
          ))}
        </div>
      </section>
      <section className="grid">
        <Stat label="Today" value={<>{fx.signed(s.day_pnl)} <span className={`sub ${tone(s.day_pnl)}`}>{spct(s.day_pnl_pct)}</span></>} cls={tone(s.day_pnl)} />
        <Stat label="Invested" value={`${fx.plain(s.invested)} · ${pct(s.equity ? s.invested / s.equity : 0, 0)}`} />
        <Stat label="Cash" value={fx.plain(s.cash)} />
        <Stat label="From peak" value={s.drawdown > 0.0005 ? `−${pct(s.drawdown)}` : "0.0%"} />
      </section>
      {many && (
        <>
          <h3>Breakdown by wallet</h3>
          <section className="card list">
            {s.wallets.map((w) => (
              <button className="row wallet-row" key={w.id} onClick={() => onOpen(w.id)}>
                <span className="between">
                  <span className="grow"><b>{w.name}</b><small>{w.title}{w.status !== "running" && ` · ${w.status}`}</small></span>
                  <span className="right"><b>{fx.plain(w.equity)} {fx.unit}</b><small className={tone(w.pnl)}>{fx.signed(w.pnl)} ({spct(w.pnl_pct)})</small></span>
                </span>
                <span className="share" aria-hidden="true"><i style={{ width: `${s.equity ? (w.equity / s.equity) * 100 : 0}%` }} /></span>
                <span className="facts">
                  <span><small>Today</small><span className={tone(w.day_pnl)}>{fx.signed(w.day_pnl)}</span></span>
                  <span><small>Allocated</small>{fx.plain(w.budget)}</span>
                  <span><small>Invested</small>{pct(w.equity ? w.invested / w.equity : 0, 0)}</span>
                  <span><small>Positions</small>{w.positions}</span>
                </span>
              </button>
            ))}
          </section>
          <small className="hint">Tap a wallet to manage it.</small>
        </>
      )}
    </>
  );
}

const Tag = ({ item, wallets }) => {
  const i = Math.max(0, wallets.findIndex((w) => w.id === item.wallet_id));
  return <span className={`tag t${i % 5}`}>{item.wallet}</span>;
};

function Positions({ wallets }) {
  const q = usePoll("/overview/positions");
  if (!q.data) return <Loading q={q} />;
  const { positions, orders } = q.data;
  const value = positions.reduce((a, p) => a + p.value, 0);
  const pnl = positions.reduce((a, p) => a + p.pnl, 0);
  return (
    <>
      <h3>Open positions</h3>
      {positions.length === 0 && <div className="card muted">No open positions. Everything is in USDT.</div>}
      {positions.length > 1 && (
        <section className="grid">
          <Stat label={`Total in ${positions.length} positions`} value={`${num(value)} USDT`} />
          <Stat label="Profit / loss" value={<>{money(pnl)} <span className={`sub ${tone(pnl)}`}>{spct(pnl / (value - pnl))}</span></>} cls={tone(pnl)} />
        </section>
      )}
      {positions.map((p) => (
        <section className="card" key={`${p.wallet_id}-${p.symbol}`}>
          <div className="between">
            <div className="grow">
              <div className="tagged"><b className="title">{coin(p.symbol)}</b><Tag item={p} wallets={wallets} /></div>
              <small>{+p.qty.toFixed(6)} {coin(p.symbol)}</small>
            </div>
            <div className="right nowrap"><b>{num(p.value)} USDT</b><small className={tone(p.pnl)}>{money(p.pnl)} ({spct(p.pnl_pct)})</small></div>
          </div>
          <dl>
            <dt>Entry</dt><dd>{px(p.entry)}</dd>
            <dt>Price</dt><dd>{px(p.price)}</dd>
            <dt>Share of wallet</dt><dd>{pct(p.weight)}{p.target != null && ` (target ${pct(p.target)})`}</dd>
            <dt>Stop-loss</dt><dd>{p.stop ? px(p.stop) : "–"}</dd>
            <dt>Stop held by</dt><dd>{p.stop_on_exchange ? "Exchange order" : "Bot"}</dd>
          </dl>
        </section>
      ))}
      <h3>Open orders</h3>
      <section className="card list">
        {orders.length === 0 && <p className="muted">No open orders.</p>}
        {orders.map((o) => (
          <div className="row between" key={`${o.wallet_id}-${o.client_id}`}>
            <div className="grow">
              <div className="tagged"><b>{o.side === "BUY" ? "Buy" : "Sell"} {coin(o.symbol)}</b><Tag item={o} wallets={wallets} /></div>
              <small>{o.type.replace("_", " ").toLowerCase()} · {+o.qty.toFixed(6)}</small>
            </div>
            <div className="right nowrap">{px(o.stop_price || o.price)}<small>{o.stop_price ? "trigger" : "limit"}</small></div>
          </div>
        ))}
      </section>
    </>
  );
}

function usePaged(path, field, version) {
  const [state, setState] = useState({ items: [], total: null, error: "" });
  const [busy, setBusy] = useState(false);
  const load = (offset) => {
    setBusy(true);
    return api(`${path}?limit=30&offset=${offset}`).then((d) => {
      setState((old) => ({ items: offset ? [...old.items, ...d[field]] : d[field], total: d.total, error: "" }));
    }).catch((e) => setState((old) => ({ ...old, error: e.message }))).finally(() => setBusy(false));
  };
  useEffect(() => { load(0); }, [path, version]);
  return { ...state, busy, more: () => load(state.items.length) };
}

function Paged({ list, empty, children }) {
  return (
    <>
      {list.error && <div className="banner warn">{list.error}</div>}
      {list.total === null && !list.error && <p className="muted pad">Loading…</p>}
      {list.total === 0 && <div className="card muted">{empty}</div>}
      {list.items.length > 0 && <section className="card list">{list.items.map(children)}</section>}
      {list.total > list.items.length && <button className="btn" disabled={list.busy} onClick={list.more}>Show more</button>}
    </>
  );
}

function History({ s }) {
  const [view, setView] = useState("trades");
  return (
    <>
      <div className="seg views" role="group" aria-label="History view">
        {[["trades", "Trades"], ["activity", "Activity"]].map(([id, label]) => (
          <button key={id} className={view === id ? "on" : ""} aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>
        ))}
      </div>
      {view === "trades" ? <Trades s={s} /> : <Activity s={s} />}
    </>
  );
}

function Trades({ s }) {
  const list = usePaged("/overview/trades", "trades", s.trades);
  return (
    <>
      <section className="grid three">
        <Stat label="Trades" value={s.trades} />
        <Stat label="Realized" value={money(s.realized)} cls={tone(s.realized)} />
        <Stat label="Fees" value={num(s.fees, s.fees < 0.1 ? 3 : 2)} />
      </section>
      <Paged list={list} empty="No trades yet.">
        {(t) => (
          <div className="row" key={t.id}>
            <div className="between">
              <div className="tagged grow"><b className="nowrap"><span className={t.side === "BUY" ? "up" : "down"}>{t.side === "BUY" ? "Buy" : "Sell"}</span> {coin(t.symbol)}</b><Tag item={t} wallets={s.wallets} /></div>
              <b className="nowrap">{num(t.value)} USDT</b>
            </div>
            <div className="between">
              <small>at {px(t.price)} · fee {num(t.fee, 3)}</small>
              {t.pnl != null && <small className={tone(t.pnl)}>{money(t.pnl)}</small>}
            </div>
            <small>{t.reason}</small>
            <small>{when(t.ts)}</small>
          </div>
        )}
      </Paged>
    </>
  );
}

function Activity({ s }) {
  const list = usePaged("/overview/activity", "events", s.events[0]?.id);
  return (
    <Paged list={list} empty="Nothing yet.">
      {(e) => (
        <div key={e.id} className="row event">
          <i className={`dot ${e.level}`} />
          <div className="grow">
            <div>{e.message}</div>
            <div className="tagged meta"><Tag item={e} wallets={s.wallets} /><small>{when(e.ts)}</small></div>
          </div>
        </div>
      )}
    </Paged>
  );
}

const ACTIONS = {
  pause: ["Pause", "The bot stops making trades. Coins it already bought stay where they are, with their stop-loss."],
  resume: ["Resume", "The bot starts trading again."],
  emergency_stop: ["Emergency stop", "The bot sells every coin it bought and stops trading."],
};
const limit = (v) => `${+(v * 100).toFixed(1)}%`;
const STATUS = { running: "Running", paused: "Paused", halted: "Stopped" };
const names = (list) => {
  const c = list.map(coin);
  return c.length < 2 ? c.join("") : `${c.slice(0, -1).join(", ")} and ${c[c.length - 1]}`;
};

function doing(w, bot) {
  if (w.status !== "running") {
    const held = bot.held.length ? ` Still holding ${names(bot.held)}.` : "";
    return `${w.status_reason || STATUS[w.status]}.${held}`.replace("..", ".");
  }
  return {
    holding: `Holding ${names(bot.held)}.`,
    checking: "Checking the market…",
    waiting: "Waiting in USDT for a clearer uptrend.",
    too_small: "Waiting in USDT. The amount it wants to buy is below the 1 USDT minimum order.",
    pending: `Waiting in USDT. Watching ${names(bot.wanted)} for a buy.`,
  }[bot.state];
}

function Bot({ s, focus, refresh, notify }) {
  const q = usePoll("/overview/bots");
  const [ask, setAsk] = useState(null);
  const [open, setOpen] = useState(null);
  const ready = !!q.data;
  useEffect(() => {
    if (ready && focus != null) document.getElementById(`bot-${focus}`)?.scrollIntoView({ block: "nearest" });
  }, [ready, focus]);
  if (!q.data) return <Loading q={q} />;

  const many = s.wallets.length > 1;
  const anyRunning = s.wallets.some((w) => w.status === "running");
  const anyPaused = s.wallets.some((w) => w.status === "paused");

  const run = async () => {
    const path = ask.wallet ? `/control?wallet=${ask.wallet.id}` : "/overview/control";
    try {
      const r = await api(path, { method: "POST", body: { action: ask.action, confirm: true } });
      notify({ text: r.message });
      tg?.HapticFeedback?.notificationOccurred("success");
    } finally {
      await Promise.all([refresh(), q.reload()]);
    }
  };
  const target = ask && (ask.wallet ? (many ? ask.wallet.name : "the bot") : ask.action === "resume" ? "paused wallets" : "all wallets");

  return (
    <>
      {many && (anyRunning || anyPaused) && (
        <div className="pair top">
          {anyRunning && <button className="btn" onClick={() => setAsk({ action: "pause" })}>Pause all</button>}
          {anyPaused && <button className="btn primary" onClick={() => setAsk({ action: "resume" })}>Resume all</button>}
        </div>
      )}
      {s.wallets.map((w) => {
        const bot = q.data.bots.find((b) => b.id === w.id);
        if (!bot) return null;
        const running = w.status === "running";
        const canStop = w.status !== "halted" || w.positions > 0;
        const shown = open === w.id;
        return (
          <section className={`card bot ${focus === w.id ? "focus" : ""}`} id={`bot-${w.id}`} key={w.id}>
            <div className="between">
              <div className="grow"><b className="title">{w.name}</b><small>{w.title} · {num(w.equity)} USDT</small></div>
              <span className={`status ${w.status}`}>{STATUS[w.status] || w.status}</span>
            </div>
            <p className="doing">{doing(w, bot)}</p>
            <div className="pair">
              <button className={`mini ${running ? "" : "primary"}`} onClick={() => setAsk({ action: running ? "pause" : "resume", wallet: w })}>
                {running ? "Pause" : "Resume"}
              </button>
              {canStop && <button className="mini danger" onClick={() => setAsk({ action: "emergency_stop", wallet: w })}>Emergency stop</button>}
            </div>
            <button className="link more" aria-expanded={shown} onClick={() => setOpen(shown ? null : w.id)}>
              {shown ? "Hide details" : "How it works"}
            </button>
            {shown && (
              <div className="details">
                <p>{bot.description} It checks the market once a day.</p>
                <ul className="tips">
                  <li>Invests at most {limit(bot.limits.max_exposure)} of this wallet.</li>
                  <li>Sells a coin if it drops {limit(bot.limits.stop_pct)} from its price at the daily check.</li>
                  <li>Stops buying for the day after a {limit(bot.limits.daily_loss_limit)} daily loss.</li>
                  <li>Sells everything and stops if the wallet falls {limit(bot.limits.max_drawdown)} from its high.</li>
                </ul>
                {bot.backtest && (
                  <small>
                    In a test on prices since {new Date(bot.backtest.start * 1000).getFullYear()}, this strategy made about {spct(bot.backtest.cagr, 1)} a year
                    and its worst drop was {pct(bot.backtest.max_drawdown, 0)}. Future results can differ.
                  </small>
                )}
              </div>
            )}
          </section>
        );
      })}
      {many && s.wallets.some((w) => w.status !== "halted" || w.positions > 0) && (
        <button className="btn danger" onClick={() => setAsk({ action: "emergency_stop" })}>Emergency stop all wallets</button>
      )}
      {ask && (
        <Confirm danger={ask.action === "emergency_stop"} title={`${ACTIONS[ask.action][0]} ${ask.action === "emergency_stop" ? `for ${target}` : target}?`}
          text={ACTIONS[ask.action][1]} label={`Confirm: ${ACTIONS[ask.action][0].toLowerCase()}`}
          onConfirm={run} onClose={() => setAsk(null)} />
      )}
    </>
  );
}
