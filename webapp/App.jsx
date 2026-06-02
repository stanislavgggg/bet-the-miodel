/**
 * Beat the Model — Mini App
 *
 * KEY UX FIX: AI reasoning is HIDDEN until after the user locks their pick.
 * This creates genuine tension — the user commits without knowing the AI's view.
 * The reveal becomes the payoff moment that makes the game addictive.
 *
 * Flow:
 *   1. See match + bare probability bars (no AI pick revealed)
 *   2. Choose home / draw / away
 *   3. Lock it in → AI reasoning revealed instantly
 *   4. Wait for result (shown when admin sets it)
 *   5. Result reveal: animated, score-aware, share prompt
 */

import { useState, useEffect, useCallback, useRef } from "react";

const API_BASE   = import.meta.env.VITE_API_BASE   || "https://your-bot.railway.app";
const API_SECRET = import.meta.env.VITE_API_SECRET || "changeme";
const tg         = window.Telegram?.WebApp;
const userId     = tg?.initDataUnsafe?.user?.id   || null;
const firstName  = tg?.initDataUnsafe?.user?.first_name || "Player";

if (tg) {
  tg.ready();
  tg.expand();
  tg.setHeaderColor("#050505");
  tg.setBackgroundColor("#050505");
}

// Open a t.me link reliably from inside Telegram WebView.
// Plain <a href> often fails to switch to the native app — use the SDK.
function openTg(url) {
  if (!url) return;
  if (tg?.openTelegramLink && url.startsWith("https://t.me/")) {
    tg.openTelegramLink(url);
  } else if (tg?.openLink) {
    tg.openLink(url);
  } else {
    window.open(url, "_blank");
  }
}


// ── API ───────────────────────────────────────────────────────────────────────
async function api(path, opts = {}) {
  const r = await fetch(`${API_BASE}${path}`, {
    headers: { "X-Secret": API_SECRET, "Content-Type": "application/json" },
    ...opts,
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

// ── Design system ─────────────────────────────────────────────────────────────
const C = {
  bg:      "#050505",
  s1:      "#0f0f0f",
  s2:      "#171717",
  border:  "#222",
  red:     "#ff3333",
  green:   "#22c55e",
  amber:   "#f59e0b",
  text:    "#eeeeee",
  muted:   "#999",
  dim:     "#444",
  blue:    "#6366f1",
};

const css = String.raw`
  @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700;800&display=swap');
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: ${C.bg}; overscroll-behavior: none; }
  @keyframes slideUp   { from { opacity:0; transform:translateY(16px) } to { opacity:1; transform:none } }
  @keyframes pop       { 0%{transform:scale(1)} 40%{transform:scale(1.18)} 100%{transform:scale(1)} }
  @keyframes shimmer   { from{background-position:200% 0} to{background-position:-200% 0} }
  @keyframes countdown { from{width:100%} to{width:0%} }
  @keyframes pulse2    { 0%,100%{opacity:.7} 50%{opacity:1} }
`;

// ── Helpers ───────────────────────────────────────────────────────────────────
const chip = (label, color) => (
  <span style={{
    display:"inline-block", padding:"2px 8px", borderRadius:99,
    fontSize:10, fontWeight:700, letterSpacing:".06em",
    background:`${color}22`, color, border:`1px solid ${color}44`,
  }}>{label}</span>
);

// ── Streak pips ───────────────────────────────────────────────────────────────
function StreakPips({ streak, target }) {
  return (
    <div style={{ display:"flex", gap:5, alignItems:"center" }}>
      {Array.from({length:target}).map((_,i) => (
        <div key={i} style={{
          flex:1, height:5, borderRadius:3,
          background: i < streak ? C.red : C.border,
          transition:"background .4s ease",
        }}/>
      ))}
      <span style={{ fontSize:11, color:C.muted, marginLeft:4, whiteSpace:"nowrap" }}>
        {streak}/{target}
      </span>
    </div>
  );
}

// ── Probability bar (shown without AI label until revealed) ───────────────────
function ProbBar({ label, pct, revealed, isAiPick, isUserPick, result, outcome }) {
  const isResult    = outcome && label.toLowerCase() === (outcome === "draw" ? "draw" : "").toLowerCase();
  const highlight   = revealed && isAiPick;
  const barColor    = !revealed ? C.dim :
                      isAiPick  ? C.red :
                      C.border;
  const textColor   = highlight ? C.red : revealed ? C.muted : C.dim;

  return (
    <div style={{ marginBottom:8 }}>
      <div style={{ display:"flex", justifyContent:"space-between", fontSize:12, marginBottom:4 }}>
        <span style={{ color: textColor, fontWeight: highlight ? 700 : 400 }}>{label}</span>
        <span style={{ color: revealed ? (isAiPick ? C.red : C.dim) : C.dim }}>
          {revealed ? `${pct}%` : "—%"}
        </span>
      </div>
      <div style={{ height:3, background:C.border, borderRadius:2, overflow:"hidden" }}>
        <div style={{
          height:"100%", width: revealed ? `${pct}%` : "0%",
          background: highlight ? C.red : C.dim,
          borderRadius:2, transition:"width 1s cubic-bezier(.4,0,.2,1) .1s",
        }}/>
      </div>
    </div>
  );
}

// ── Pick button ───────────────────────────────────────────────────────────────
function PickBtn({ side, label, sublabel, selected, locked, outcome, aiPick, onPick }) {
  const isWin  = locked && outcome && side === outcome && side !== aiPick && selected;
  const isLoss = locked && outcome && side !== outcome && selected;
  const isAI   = locked && outcome && side === aiPick  && side !== (selected ? side : "");
  const isSel  = selected && !outcome;

  const border = isWin  ? C.green  :
                 isLoss ? C.red    :
                 isAI   ? C.blue   :
                 isSel  ? C.red    : C.border;
  const bg     = isWin  ? "#0a200a" :
                 isLoss ? "#200a0a" :
                 isAI   ? "#0a0a20" :
                 isSel  ? "#200a0a" : C.s1;
  const color  = isWin  ? C.green  :
                 isLoss ? "#ff6666" :
                 isAI   ? "#8888ff" :
                 isSel  ? C.red    : C.text;
  const icon   = isWin ? "✅" : isLoss ? "❌" : isAI ? "🤖" : "";

  return (
    <button onClick={() => !locked && onPick(side)} style={{
      flex:1, padding:"14px 6px", textAlign:"center",
      background:bg, border:`1.5px solid ${border}`, borderRadius:12,
      cursor: locked ? "default" : "pointer",
      color, fontFamily:"'Space Grotesk',sans-serif",
      transition:"all .15s", animation: (isWin||isLoss) ? "pop .4s ease" : "none",
    }}>
      <div style={{ fontSize:20, marginBottom:3, minHeight:24 }}>{icon}</div>
      <div style={{ fontSize:13, fontWeight:700, lineHeight:1.3 }}>{label}</div>
      <div style={{ fontSize:10, color:C.muted, marginTop:3 }}>{sublabel}</div>
    </button>
  );
}

// ── Lock button ───────────────────────────────────────────────────────────────
function LockBtn({ disabled, onClick }) {
  return (
    <button onClick={onClick} disabled={disabled} style={{
      width:"100%", padding:"14px 0", marginTop:10,
      background: disabled ? C.s2 : C.red,
      color: disabled ? C.dim : "#fff",
      border:"none", borderRadius:12,
      fontSize:15, fontWeight:700,
      fontFamily:"'Space Grotesk',sans-serif",
      cursor: disabled ? "default" : "pointer",
      transition:"all .2s",
    }}>
      {disabled ? "Choose a side first" : "Lock it in →"}
    </button>
  );
}

// ── AI Reveal card ────────────────────────────────────────────────────────────
function AIReveal({ ai, match, visible }) {
  if (!visible) return null;
  const pickLabel = ai.pick === "home" ? match.home : ai.pick === "away" ? match.away : "Draw";
  const confColor = ai.confidence === "High" ? C.red : C.amber;
  return (
    <div style={{
      background:C.s2, border:`1px solid ${C.border}`,
      borderRadius:12, padding:"14px 16px", marginTop:10,
      animation:"slideUp .3s ease",
    }}>
      <div style={{ display:"flex", alignItems:"center", gap:8, marginBottom:10 }}>
        <span style={{ fontSize:18 }}>🤖</span>
        <div>
          <div style={{ fontSize:12, fontWeight:700, color:C.text }}>THE MODEL PICKED</div>
          <div style={{ fontSize:11, color:C.muted }}>
            <span style={{ color:C.red, fontWeight:600 }}>{pickLabel}</span>
            {" · "}
            <span style={{ color:confColor }}>{ai.confidence} confidence</span>
          </div>
        </div>
      </div>
      <p style={{ fontSize:12, color:"#ccc", lineHeight:1.65, fontStyle:"italic", margin:"0 0 12px" }}>
        "{ai.reasoning}"
      </p>
      <ProbBar label={match.home}  pct={ai.home_win_pct} revealed isAiPick={ai.pick==="home"}/>
      <ProbBar label="Draw"        pct={ai.draw_pct}     revealed isAiPick={ai.pick==="draw"}/>
      <ProbBar label={match.away}  pct={ai.away_win_pct} revealed isAiPick={ai.pick==="away"}/>
    </div>
  );
}

// ── Verdict card ──────────────────────────────────────────────────────────────
function VerdictCard({ outcome, userPick, aiPick, streak, bestStreak, channelUrl, rank, match }) {
  const userRight = userPick === outcome;
  const aiRight   = aiPick   === outcome;
  const isDraw    = userPick === "draw" && userRight;

  const label = { home: match.home, draw: "Draw", away: match.away };

  let icon, title, sub, border;
  if (userRight && !aiRight && !isDraw) {
    icon = "🏆"; title = "You beat the Model"; border = C.green;
    sub = streak > 1 ? `${streak}-day streak 🔥` : "First win. More tomorrow.";
  } else if (aiRight && !userRight) {
    icon = "🤖"; title = "The Model wins this one"; border = C.red;
    const prev = streak === 0 ? "Streak reset." : `Streak at ${streak}.`;
    sub = prev + " Come back tomorrow.";
  } else if (isDraw && userRight) {
    icon = "🤝"; title = "Right call — but draw freezes the streak"; border = C.amber;
    sub = `Streak stays at ${streak}. Home or away wins count.`;
  } else {
    icon = "🤝"; title = userRight ? "Both right" : "Both wrong"; border = C.dim;
    sub = `Streak holds at ${streak}.`;
  }

  const shareText = streak >= 3
    ? `I just beat the AI ${streak} days in a row on Beat the Model ⚔️ @BeatTheModelBot`
    : `I'm on a ${streak}-day streak on Beat the Model. Can you beat me? @BeatTheModelBot`;

  return (
    <div style={{
      background:C.s2, border:`1.5px solid ${border}`,
      borderRadius:14, padding:"18px 16px", marginTop:12,
      animation:"slideUp .4s ease",
    }}>
      <div style={{ fontSize:28, marginBottom:8, animation:"pop .5s ease" }}>{icon}</div>
      <div style={{ fontSize:16, fontWeight:700, marginBottom:4, color:C.text }}>{title}</div>
      <div style={{ fontSize:13, color:C.muted, marginBottom:12 }}>{sub}</div>

      {rank && (
        <div style={{ fontSize:11, color:C.dim, marginBottom:10 }}>
          Rank: <span style={{ color:C.red, fontWeight:700 }}>#{rank}</span> overall
        </div>
      )}

      {channelUrl && (userRight && !aiRight) && (
        <button onClick={() => openTg(channelUrl)} style={{
          width:"100%", padding:"12px", background:C.red, color:"#fff",
          border:"none", borderRadius:10, fontSize:14, fontWeight:700,
          fontFamily:"'Space Grotesk',sans-serif", cursor:"pointer",
          marginBottom:10, display:"block",
        }}>
          🔑 Enter the channel →
        </button>
      )}

      {streak > 0 && (
        <button
          onClick={() => openTg(`https://t.me/share/url?text=${encodeURIComponent(shareText)}`)}
          style={{
            width:"100%", padding:"10px", background:"transparent",
            color:C.muted, border:`1px solid ${C.border}`,
            borderRadius:10, fontSize:13, fontWeight:500,
            fontFamily:"'Space Grotesk',sans-serif", cursor:"pointer",
            display:"block",
          }}>
          📤 Share your streak
        </button>
      )}
    </div>
  );
}

// ── Main App ──────────────────────────────────────────────────────────────────
const STREAK_TARGET = 3;

export default function App() {
  const [data,     setData]     = useState(null);
  const [loading,  setLoading]  = useState(true);
  const [error,    setError]    = useState(null);
  const [pick,     setPick]     = useState(null);      // user's current choice
  const [locked,   setLocked]   = useState(false);     // pick locked in
  const [aiShown,  setAiShown]  = useState(false);     // AI reasoning revealed
  const [saving,   setSaving]   = useState(false);
  const [tab,      setTab]      = useState("match");   // match | board
  const [board,    setBoard]    = useState(null);
  const pollRef = useRef(null);

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const d = await api(`/match?user_id=${userId || 0}`);
      setData(d);
      if (d.has_picked) {
        setLocked(true);
        setPick(d.user_pick);
        setAiShown(true);  // reveal AI once user has already picked
      }
    } catch (e) {
      setError("Couldn't load today's match. Try again.");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
    // Poll for result every 90s if user has picked but no result yet
    pollRef.current = setInterval(() => {
      if (data?.has_picked && !data?.result) {
        api(`/match?user_id=${userId || 0}`)
          .then(d => setData(d))
          .catch(() => {});
      }
    }, 90_000);
    return () => clearInterval(pollRef.current);
  }, [load]);

  const loadBoard = useCallback(async () => {
    if (board) return;
    try {
      const d = await api("/leaderboard");
      setBoard(d);
    } catch {}
  }, [board]);

  useEffect(() => {
    if (tab === "board") loadBoard();
  }, [tab, loadBoard]);

  const handleLock = async () => {
    if (!pick || locked || saving) return;
    setSaving(true);
    try {
      if (userId) {
        await api("/pick", {
          method:"POST",
          body: JSON.stringify({ user_id: userId, pick }),
        });
      }
      setLocked(true);
      setAiShown(true);  // KEY: reveal AI only NOW
      await load();
    } catch {
      // Even if save fails in demo, show reveal
      setLocked(true);
      setAiShown(true);
    }
    setSaving(false);
  };

  // ── Demo mode (no Telegram userId) ─────────────────────────────────────────
  const DEMO = !userId;
  const demoData = {
    match:   { home:"Arsenal", away:"Chelsea", league:"Premier League", time:"20:00" },
    ai:      { pick:"home", confidence:"High", reasoning:"Arsenal are unbeaten in 8 home games. Chelsea's away record has been inconsistent — 3 losses in last 5 on the road.", home_win_pct:52, draw_pct:26, away_win_pct:22 },
    date:    new Date().toISOString().slice(0,10),
    result:  null,
    user_pick: null, has_picked:false,
    streak:3, best_streak:4, wins:7, losses:3, draws:1,
    channel_unlocked:true, channel_url:"#demo",
    rank:12,
  };
  const d = data || (DEMO ? demoData : null);

  // ── Loading / Error ─────────────────────────────────────────────────────────
  if (loading && !DEMO) return (
    <div style={{ minHeight:"100vh", background:C.bg, display:"flex", alignItems:"center", justifyContent:"center", flexDirection:"column", gap:12, fontFamily:"'Space Grotesk',sans-serif" }}>
      <style>{css}</style>
      <div style={{ color:C.red, fontSize:24, animation:"pulse2 1.2s infinite" }}>⚔️</div>
      <div style={{ color:C.muted, fontSize:13 }}>Loading today's match...</div>
    </div>
  );

  if (error) return (
    <div style={{ minHeight:"100vh", background:C.bg, display:"flex", alignItems:"center", justifyContent:"center", flexDirection:"column", gap:16, padding:24, fontFamily:"'Space Grotesk',sans-serif" }}>
      <style>{css}</style>
      <div style={{ color:C.red, fontSize:13 }}>{error}</div>
      <button onClick={load} style={{ padding:"10px 24px", background:C.red, color:"#fff", border:"none", borderRadius:8, cursor:"pointer", fontSize:14, fontFamily:"'Space Grotesk',sans-serif" }}>Retry</button>
    </div>
  );

  if (!d) return null;

  const { match, ai, result, user_pick, has_picked, streak, channel_unlocked, channel_url, rank } = d;
  const finalPick  = has_picked ? user_pick : pick;
  const showVerdict = locked && result;

  // ── Render ─────────────────────────────────────────────────────────────────
  return (
    <div style={{ minHeight:"100vh", background:C.bg, color:C.text, fontFamily:"'Space Grotesk',sans-serif", display:"flex", flexDirection:"column", maxWidth:420, margin:"0 auto" }}>
      <style>{css}</style>

      {/* Header */}
      <div style={{ padding:"18px 16px 0", display:"flex", justifyContent:"space-between", alignItems:"flex-start" }}>
        <div>
          <div style={{ fontSize:10, color:C.red, letterSpacing:".14em", fontWeight:700 }}>BEAT THE MODEL</div>
          <div style={{ fontSize:12, color:C.muted, marginTop:2 }}>{match.league} · {match.time}</div>
        </div>
        <div style={{ textAlign:"right" }}>
          <div style={{ fontSize:10, color:C.muted }}>streak</div>
          <div style={{ fontSize:22, fontWeight:800, color: streak > 0 ? C.red : C.dim }}>{streak} 🔥</div>
        </div>
      </div>

      {/* Streak progress bar */}
      <div style={{ padding:"10px 16px 0" }}>
        <StreakPips streak={streak} target={STREAK_TARGET}/>
        <div style={{ fontSize:9, color:C.dim, marginTop:4 }}>
          {channel_unlocked
            ? "🏆 Channel unlocked"
            : `${STREAK_TARGET - streak} more win${STREAK_TARGET - streak !== 1 ? "s" : ""} to unlock`}
        </div>
      </div>

      {/* Tabs */}
      <div style={{ display:"flex", padding:"12px 16px 0", borderBottom:`1px solid ${C.border}`, marginTop:8 }}>
        {["match","board"].map(t => (
          <button key={t} onClick={() => setTab(t)} style={{
            flex:1, padding:"8px 0", background:"none", border:"none",
            borderBottom:`2px solid ${tab===t ? C.red : "transparent"}`,
            color: tab===t ? C.text : C.muted,
            fontSize:12, fontWeight: tab===t ? 700 : 400,
            fontFamily:"'Space Grotesk',sans-serif", cursor:"pointer",
            textTransform:"capitalize", transition:"all .15s",
          }}>{t === "board" ? "leaderboard" : t}</button>
        ))}
      </div>

      {/* Match tab */}
      {tab === "match" && (
        <div style={{ flex:1, padding:"14px 16px", display:"flex", flexDirection:"column", gap:12, animation:"slideUp .25s ease" }}>

          {/* Match card */}
          <div style={{ background:C.s1, border:`1px solid ${C.border}`, borderRadius:12, padding:"18px 16px", textAlign:"center" }}>
            <div style={{ display:"flex", alignItems:"center", justifyContent:"center", gap:12 }}>
              <div style={{ flex:1, textAlign:"right" }}>
                <div style={{ fontSize:15, fontWeight:700 }}>{match.home}</div>
                <div style={{ fontSize:9, color:C.muted, marginTop:2, letterSpacing:".08em" }}>HOME</div>
              </div>
              <div style={{ fontSize:12, color:C.dim, fontWeight:800, padding:"0 8px" }}>VS</div>
              <div style={{ flex:1, textAlign:"left" }}>
                <div style={{ fontSize:15, fontWeight:700 }}>{match.away}</div>
                <div style={{ fontSize:9, color:C.muted, marginTop:2, letterSpacing:".08em" }}>AWAY</div>
              </div>
            </div>
            {result && (
              <div style={{ marginTop:14, paddingTop:12, borderTop:`1px solid ${C.border}` }}>
                <div style={{ fontSize:10, color:C.muted, letterSpacing:".1em" }}>RESULT</div>
                <div style={{ fontSize:17, fontWeight:700, color:C.green, marginTop:4 }}>
                  {result === "home" ? match.home : result === "away" ? match.away : "Draw"}
                </div>
              </div>
            )}
          </div>

          {/* Probability bars — hidden until lock */}
          {!locked && (
            <div style={{ background:C.s1, border:`1px solid ${C.border}`, borderRadius:12, padding:"14px 16px" }}>
              <div style={{ fontSize:11, color:C.muted, marginBottom:12, display:"flex", alignItems:"center", gap:6 }}>
                <span style={{ fontSize:14 }}>🤖</span>
                <span>AI confidence — <span style={{ color:C.dim }}>revealed after your pick</span></span>
              </div>
              <ProbBar label={match.home} pct={ai.home_win_pct} revealed={false}/>
              <ProbBar label="Draw"       pct={ai.draw_pct}     revealed={false}/>
              <ProbBar label={match.away} pct={ai.away_win_pct} revealed={false}/>
              <div style={{ fontSize:10, color:C.dim, marginTop:8, textAlign:"center" }}>
                Pick first. AI reasoning revealed after you lock in.
              </div>
            </div>
          )}

          {/* AI reveal (shown only after lock) */}
          <AIReveal ai={ai} match={match} visible={aiShown}/>

          {/* Pick section */}
          {!locked && (
            <div>
              <div style={{ fontSize:10, color:C.muted, letterSpacing:".1em", marginBottom:10, fontWeight:600 }}>
                YOUR PREDICTION
              </div>
              <div style={{ display:"flex", gap:8 }}>
                <PickBtn side="home" label={match.home} sublabel="Home win" selected={pick==="home"} locked={false} onPick={setPick}/>
                <PickBtn side="draw" label="Draw" sublabel="Draw" selected={pick==="draw"} locked={false} onPick={setPick}/>
                <PickBtn side="away" label={match.away} sublabel="Away win" selected={pick==="away"} locked={false} onPick={setPick}/>
              </div>
              <LockBtn disabled={!pick || saving} onClick={handleLock}/>
              {pick === "draw" && (
                <div style={{ fontSize:10, color:C.dim, marginTop:8, textAlign:"center", lineHeight:1.5 }}>
                  ⚠️ Draw picks freeze the streak — they don't count as a win over the Model.
                </div>
              )}
            </div>
          )}

          {/* Locked — waiting for result */}
          {locked && !result && (
            <div>
              <div style={{ fontSize:10, color:C.muted, letterSpacing:".1em", marginBottom:10 }}>YOUR PICK</div>
              <div style={{ display:"flex", gap:8 }}>
                <PickBtn side="home" label={match.home} sublabel="Home win" selected={finalPick==="home"} locked aiPick={ai.pick} onPick={()=>{}}/>
                <PickBtn side="draw" label="Draw" sublabel="Draw" selected={finalPick==="draw"} locked aiPick={ai.pick} onPick={()=>{}}/>
                <PickBtn side="away" label={match.away} sublabel="Away win" selected={finalPick==="away"} locked aiPick={ai.pick} onPick={()=>{}}/>
              </div>
              <div style={{ marginTop:12, padding:"10px 14px", background:C.s2, borderRadius:10, fontSize:12, color:C.muted, textAlign:"center", lineHeight:1.5 }}>
                ⏳ Match hasn't kicked off yet. Result posts here automatically after the game.
              </div>
            </div>
          )}

          {/* Verdict (result known) */}
          {showVerdict && (
            <VerdictCard
              outcome={result} userPick={finalPick} aiPick={ai.pick}
              streak={streak} bestStreak={d.best_streak}
              channelUrl={channel_unlocked ? channel_url : null}
              rank={rank} match={match}
            />
          )}

          {/* Stats row */}
          <div style={{
            background:C.s1, border:`1px solid ${C.border}`, borderRadius:12,
            display:"grid", gridTemplateColumns:"1fr 1fr 1fr", gap:8,
            padding:"12px 14px", textAlign:"center",
          }}>
            {[["wins",C.green,"Wins"],["losses",C.red,"Losses"],["draws",C.dim,"Draws"]].map(([k,c,l]) => (
              <div key={k}>
                <div style={{ fontSize:20, fontWeight:800, color:c }}>{d[k] || 0}</div>
                <div style={{ fontSize:9, color:C.muted, marginTop:2 }}>{l}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Leaderboard tab */}
      {tab === "board" && (
        <div style={{ flex:1, padding:"14px 16px", animation:"slideUp .25s ease" }}>
          {board ? (
            <>
              <div style={{ display:"grid", gridTemplateColumns:"1fr 1fr", gap:8, marginBottom:14 }}>
                {[
                  [`${board.global.human_win_rate}%`, "humans beat AI"],
                  [`${board.global.today_picks}`, "picks today"],
                ].map(([v,l]) => (
                  <div key={l} style={{ background:C.s1, border:`1px solid ${C.border}`, borderRadius:10, padding:"12px 10px", textAlign:"center" }}>
                    <div style={{ fontSize:20, fontWeight:800, color:C.red }}>{v}</div>
                    <div style={{ fontSize:10, color:C.muted, marginTop:2 }}>{l}</div>
                  </div>
                ))}
              </div>
              <div style={{ fontSize:10, color:C.muted, letterSpacing:".1em", marginBottom:10 }}>TOP STREAKS</div>
              {board.leaderboard.map((u, i) => {
                const medals = ["🥇","🥈","🥉"];
                const isMe   = u.name === firstName;
                return (
                  <div key={i} style={{
                    background: isMe ? "#200a0a" : C.s1,
                    border:`1px solid ${isMe ? C.red : C.border}`,
                    borderRadius:10, padding:"11px 13px", marginBottom:7,
                    display:"flex", alignItems:"center",
                  }}>
                    <div style={{ fontSize:14, width:28 }}>{medals[i] || `${i+1}.`}</div>
                    <div style={{ flex:1 }}>
                      <div style={{ fontSize:13, fontWeight:600 }}>
                        {u.name}{u.channel_unlocked ? " 👑" : ""}
                        {isMe ? " (you)" : ""}
                      </div>
                      <div style={{ fontSize:10, color:C.muted }}>{u.wins}W / {u.losses}L</div>
                    </div>
                    <div style={{ textAlign:"right" }}>
                      <div style={{ fontSize:16, fontWeight:800, color:u.streak > 0 ? C.red : C.dim }}>
                        {u.streak} 🔥
                      </div>
                      <div style={{ fontSize:9, color:C.dim }}>best {u.best_streak}</div>
                    </div>
                  </div>
                );
              })}
            </>
          ) : (
            <div style={{ textAlign:"center", color:C.muted, padding:32 }}>Loading...</div>
          )}
        </div>
      )}

      <div style={{ height:20 }}/>
    </div>
  );
}
