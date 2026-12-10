(() => {
  const root = document.getElementById("hostRoot");
  const errBox = document.getElementById("hostError");
  const connStatus = document.getElementById("connStatus");
  const soundToggle = document.getElementById("soundToggle");
  const resetRoomBtn = document.getElementById("resetRoomBtn");

  const params = new URLSearchParams(window.location.search);
  let roomCode = params.get("room") || localStorage.getItem("fn_host_room") || "";
  let hostToken = localStorage.getItem("fn_host_token") || "";
  let hostES = null;
  let state = null;
  let lastVersion = -1;
  let lastPhase = "";
  let lastPlayerCount = 0;
  let timerSyncedAt = 0;
  let timerBaseRemaining = 0;
  let timerDuration = 1;
  let soundEnabled = true;
  let audioCtx = null;

  function ensureAudio() {
    if (!audioCtx && window.AudioContext) {
      audioCtx = new window.AudioContext();
    }
    if (audioCtx && audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
  }

  function beep(freq = 660, dur = 0.12, type = "sine", vol = 0.08) {
    if (!soundEnabled) return;
    try {
      ensureAudio();
      if (!audioCtx) return;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = type;
      osc.frequency.value = freq;
      gain.gain.value = vol;
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      gain.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + dur);
      osc.stop(audioCtx.currentTime + dur);
    } catch (_) {}
  }

  function fanfare() {
    if (!soundEnabled) return;
    [523, 659, 784, 1046].forEach((f, i) => {
      setTimeout(() => beep(f, 0.22, "triangle", 0.09), i * 110);
    });
  }

  soundToggle.addEventListener("click", () => {
    soundEnabled = !soundEnabled;
    soundToggle.textContent = soundEnabled ? "🔊 الصوت: يعمل" : "🔇 الصوت: مكتوم";
    if (soundEnabled) beep(587, 0.1);
  });

  function showError(msg) {
    if (!msg) {
      errBox.classList.add("hidden");
      return;
    }
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
    setTimeout(() => errBox.classList.add("hidden"), 4500);
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ room_code: roomCode, host_token: hostToken, ...body }),
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || "حدث خطأ غير متوقع");
    }
    return data;
  }

  resetRoomBtn.addEventListener("click", async () => {
    try {
      await postJson("/api/host/reset", { keep_players: true });
    } catch (e) {
      showError(e.message);
    }
  });

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderTeamScoresBanner(s) {
    if (s.mode !== "teams") return "";
    return `
      <div class="teams-scoreboard">
        <div class="team-score-card A">
          <div>
            <div style="font-size: 0.85rem; color: var(--team-a);">الفريق الأول</div>
            <div style="font-size: 1.25rem;">${esc(s.team_names.A)}</div>
          </div>
          <div class="team-score-val">${s.team_scores.A}</div>
        </div>
        <div class="team-score-card B">
          <div>
            <div style="font-size: 0.85rem; color: var(--team-b);">الفريق الثاني</div>
            <div style="font-size: 1.25rem;">${esc(s.team_names.B)}</div>
          </div>
          <div class="team-score-val">${s.team_scores.B}</div>
        </div>
      </div>
    `;
  }

  function renderLobby(s) {
    const isTeams = s.mode === "teams";
    const countA = s.players.filter((p) => p.team === "A").length;
    const countB = s.players.filter((p) => p.team === "B").length;
    const canStart =
      s.players.length >= s.min_players &&
      s.players.length <= s.max_players &&
      (!isTeams || (countA >= 1 && countB >= 1));

    const playerChips = s.players
      .map((p) => {
        const teamCls = isTeams ? `team-${p.team}` : "";
        const teamTag = isTeams
          ? `<button class="btn btn-ghost btn-sm" data-swap-team="${p.id}" data-next-team="${p.team === "A" ? "B" : "A"}" title="تبديل الفريق" style="padding:4px 8px;font-size:0.78rem;">${p.team === "A" ? "أ" : "ب"} ⇄</button>`
          : "";
        return `
          <div class="player-chip ${teamCls}">
            <div class="p-info">
              <span class="p-avatar">${esc(p.avatar)}</span>
              <span class="p-name">${esc(p.name)}</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px;">
              ${teamTag}
              <button class="kick-btn" data-kick="${p.id}" title="إزالة اللاعب">×</button>
            </div>
          </div>
        `;
      })
      .join("");

    const gamePills = s.available_games
      .map((g) => {
        const active = s.enabled_games.includes(g.id);
        return `
          <button type="button" class="pill-check ${active ? "active" : ""}" data-toggle-game="${g.id}">
            ${g.icon} ${esc(g.title)}
          </button>
        `;
      })
      .join("");

    const roundOptions = [4, 6, 8, 10]
      .map(
        (n) =>
          `<button type="button" class="pill-check ${s.total_rounds === n ? "active" : ""}" data-rounds="${n}">${n} جولات</button>`
      )
      .join("");

    return `
      <div class="lobby-grid">
        <section class="card" style="text-align: center;">
          <div class="glass-pill" style="margin-bottom: 8px;">📱 امسح الرمز للانضمام من جوالك</div>
          <div class="qr-box">
            <img src="/api/qr.svg?text=${encodeURIComponent(s.join_url)}&v=${encodeURIComponent(s.room_code)}" alt="QR Code" />
          </div>
          <div class="label" style="margin-top: 6px;">رمز الغرفة</div>
          <div class="room-code-banner">${esc(s.room_code)}</div>
          <div class="url-box" id="joinUrlText">${esc(s.join_url)}</div>
          <div style="display:flex; gap:8px; justify-content:center; flex-wrap:wrap; margin-top:10px;">
            <button type="button" id="copyUrlBtn" class="btn btn-ghost btn-sm">📋 نسخ الرابط</button>
            <a href="https://wa.me/?text=${encodeURIComponent(`انضم إلينا في لعبة ليلة العائلة! 🎉\nرمز الغرفة: ${s.room_code}\nالرابط: ${s.join_url}`)}" target="_blank" rel="noopener" class="btn btn-success btn-sm">💬 مشاركة عبر واتساب</a>
          </div>
          <div style="margin-top: 12px; font-size: 0.86rem; color: var(--text-muted);">
            يمسح اللاعبون الرمز أو يفتحون الرابط من جوالاتهم
          </div>
        </section>

        <section class="card">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px;">
            <h2 style="margin:0; font-size:1.35rem;">إعدادات السهرة</h2>
            <span class="glass-pill">👥 اللاعبون: ${s.players.length} / ${s.max_players} (الحد الأدنى ${s.min_players})</span>
          </div>

          <div style="margin-bottom: 16px;">
            <span class="label">نظام اللعب</span>
            <div class="segmented">
              <button type="button" class="seg-btn ${!isTeams ? "active" : ""}" data-mode="individual">👤 فردي (كل لاعب لحاله)</button>
              <button type="button" class="seg-btn ${isTeams ? "active" : ""}" data-mode="teams">⚔️ فريقين (فريق ضد فريق)</button>
            </div>
          </div>

          ${
            isTeams
              ? `
            <div style="background: rgba(255,255,255,0.04); border: 1px solid var(--border-glass); border-radius: 16px; padding: 14px; margin-bottom: 16px;">
              <div style="display:grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 10px;">
                <div>
                  <label class="label" style="color: var(--team-a);">اسم الفريق أ (${countA} لاعب)</label>
                  <input id="teamNameA" class="input-field" value="${esc(s.team_names.A)}" maxlength="24" />
                </div>
                <div>
                  <label class="label" style="color: var(--team-b);">اسم الفريق ب (${countB} لاعب)</label>
                  <input id="teamNameB" class="input-field" value="${esc(s.team_names.B)}" maxlength="24" />
                </div>
              </div>
              <div style="display:flex; gap:10px; flex-wrap:wrap;">
                <button type="button" id="saveTeamNamesBtn" class="btn btn-ghost btn-sm">💾 حفظ أسماء الفريقين</button>
                <button type="button" id="autoBalanceBtn" class="btn btn-ghost btn-sm">⚖️ توزيع اللاعبين تلقائياً</button>
              </div>
            </div>
          `
              : ""
          }

          <div style="margin-bottom: 16px;">
            <span class="label">عدد الجولات</span>
            <div class="toggle-pills">${roundOptions}</div>
          </div>

          <div style="margin-bottom: 18px;">
            <span class="label">التحديات المفعلة</span>
            <div class="toggle-pills">${gamePills}</div>
          </div>

          <div style="border-top: 1px solid var(--border-glass); padding-top: 16px;">
            <div style="display:flex; justify-content:space-between; align-items:center;">
              <h3 style="margin:0; font-size:1.1rem;">اللاعبون المنضمون</h3>
              ${isTeams ? '<span style="font-size:0.85rem;color:var(--text-muted);">اضغط ⇄ لنقل لاعب بين الفريقين</span>' : ""}
            </div>
            ${
              s.players.length === 0
                ? `<div style="padding: 26px; text-align:center; color:var(--text-muted);">في انتظار انضمام العائلة من جوالاتهم... 📱</div>`
                : `<div class="players-grid">${playerChips}</div>`
            }
          </div>

          <div style="margin-top: 22px;">
            <button type="button" id="startGameBtn" class="btn btn-success btn-lg" ${canStart ? "" : "disabled"}>
              🚀 ابدأ اللعبة الآن!
            </button>
            ${
              !canStart
                ? `<div style="text-align:center; margin-top:8px; color:var(--accent-gold); font-size:0.9rem;">
                    ${
                      s.players.length < s.min_players
                        ? `بانتظار انضمام ${s.min_players - s.players.length} لاعب على الأقل للبدء.`
                        : "يجب وجود لاعب واحد على الأقل في كل من الفريقين."
                    }
                   </div>`
                : ""
            }
          </div>
        </section>
      </div>
    `;
  }

  function renderRoundIntro(s) {
    const g = s.current_game;
    return `
      ${renderTeamScoresBanner(s)}
      <div class="card" style="text-align: center; padding: 48px 24px; max-width: 780px; margin: 20px auto;">
        <div class="glass-pill" style="margin-bottom: 16px;">الجولة ${s.current_round} من ${s.total_rounds}</div>
        <div style="font-size: 4.5rem; margin-bottom: 10px;">${g.icon}</div>
        <h1 style="margin: 0 0 12px; font-size: 2.3rem; font-weight: 900;">${esc(g.title)}</h1>
        <p style="margin: 0 auto 24px; font-size: 1.25rem; color: var(--text-muted); max-width: 540px;">
          ${esc(g.description)}
        </p>
        <div class="timer-wrap" style="max-width: 380px; margin: 0 auto 20px;">
          <div id="timerBar" class="timer-bar" style="width: 100%;"></div>
        </div>
        <button type="button" id="hostNextBtn" class="btn btn-ghost">ابدأ الجولة الآن ⚡</button>
      </div>
    `;
  }

  function renderPlaying(s) {
    const g = s.current_game;
    const r = s.round || {};
    const letters = ["أ", "ب", "ج", "د"];

    let bodyHtml = "";
    if (g.id === "trivia") {
      const answered = new Set(r.answered_ids || []);
      const opts = (r.options || [])
        .map(
          (opt, idx) => `
          <div class="trivia-opt c${idx}" style="cursor:default;">
            <span class="opt-letter">${letters[idx]}</span>
            <span>${esc(opt)}</span>
          </div>
        `
        )
        .join("");
      const statusPills = s.players
        .map(
          (p) =>
            `<span class="glass-pill" style="opacity:${answered.has(p.id) ? 1 : 0.4}; border-color:${answered.has(p.id) ? "var(--accent-emerald)" : "var(--border-glass)"}">
              ${esc(p.avatar)} ${esc(p.name)} ${answered.has(p.id) ? "✅" : "⏳"}
            </span>`
        )
        .join("");
      bodyHtml = `
        <div class="glass-pill" style="margin-bottom: 12px;">التصنيف: ${esc(r.category)}</div>
        <h2 style="font-size: 2rem; margin: 0 0 14px; line-height: 1.5;">${esc(r.question)}</h2>
        <div class="trivia-grid">${opts}</div>
        <div style="margin-top: 22px; display:flex; flex-wrap:wrap; gap:8px; justify-content:center;">${statusPills}</div>
      `;
    } else if (g.id === "number_guess") {
      const answered = new Set(r.answered_ids || []);
      const statusPills = s.players
        .map(
          (p) =>
            `<span class="glass-pill" style="opacity:${answered.has(p.id) ? 1 : 0.4}; border-color:${answered.has(p.id) ? "var(--accent-emerald)" : "var(--border-glass)"}">
              ${esc(p.avatar)} ${esc(p.name)} ${answered.has(p.id) ? "✅" : "⏳"}
            </span>`
        )
        .join("");
      bodyHtml = `
        <div style="text-align:center; padding: 18px 0;">
          <div class="glass-pill" style="margin-bottom: 14px;">🔢 اكتب تخمينك على جوالك!</div>
          <h2 style="font-size: 2.1rem; margin: 0 0 24px; line-height: 1.5;">${esc(r.question)}</h2>
          <div style="display:flex; flex-wrap:wrap; gap:8px; justify-content:center;">${statusPills}</div>
        </div>
      `;
    } else if (g.id === "family_vote") {
      const answered = new Set(r.answered_ids || []);
      const statusPills = s.players
        .map(
          (p) =>
            `<span class="glass-pill" style="opacity:${answered.has(p.id) ? 1 : 0.4}; border-color:${answered.has(p.id) ? "var(--accent-emerald)" : "var(--border-glass)"}">
              ${esc(p.avatar)} ${esc(p.name)} ${answered.has(p.id) ? "🗳️" : "⏳"}
            </span>`
        )
        .join("");
      bodyHtml = `
        <div style="text-align:center; padding: 18px 0;">
          <div class="glass-pill" style="margin-bottom: 14px;">🗳️ صوّت سراً من جوالك!</div>
          <h2 style="font-size: 2.1rem; margin: 0 0 24px; line-height: 1.5;">${esc(r.prompt)}</h2>
          <div style="display:flex; flex-wrap:wrap; gap:8px; justify-content:center;">${statusPills}</div>
        </div>
      `;
    } else if (g.id === "taboo" || g.id === "charades") {
      const actor = r.active_player || {};
      const teamLabel =
        s.mode === "teams" && r.active_team
          ? `<span class="glass-pill" style="border-color:${r.active_team === "A" ? "var(--team-a)" : "var(--team-b)"};">${esc(s.team_names[r.active_team])}</span>`
          : "";
      const logsHtml = (r.recent_logs || [])
        .map((log) => {
          const icon = log.status === "correct" ? "✅" : log.status === "skip" ? "⏭️" : "❌";
          const extra = log.guesser ? ` — خمّنها: ${esc(log.guesser)}` : "";
          return `<div class="glass-pill">${icon} ${esc(log.card)}${extra}</div>`;
        })
        .join("");

      bodyHtml = `
        <div style="text-align:center; padding: 14px 0;">
          <div style="display:flex; justify-content:center; gap:10px; flex-wrap:wrap; margin-bottom:14px;">
            <span class="glass-pill">دور ${r.subturn_index + 1} من ${r.subturns_total}</span>
            ${teamLabel}
          </div>
          <div style="font-size: 4rem; margin-bottom: 6px;">${esc(actor.avatar || "🎤")}</div>
          <h2 style="font-size: 2rem; margin: 0 0 8px;">دور: ${esc(actor.name || "")}</h2>
          <p style="color: var(--text-muted); font-size: 1.15rem; margin: 0 0 20px;">
            ${
              g.id === "taboo"
                ? "يشرح الكلمة السرية الظاهرة على جواله بدون نطق الكلمات الممنوعة!"
                : "يمثّل الجملة السرية بالحركات فقط بدون كلام!"
            }
          </p>

          <div style="display:flex; justify-content:center; gap:14px; flex-wrap:wrap; margin-bottom:18px;">
            <span class="glass-pill" style="font-size:1.1rem; border-color:var(--accent-emerald);">✅ بطاقات محلولة: ${r.turn_cards_won || 0}</span>
            ${
              g.id === "taboo"
                ? `<span class="glass-pill" style="font-size:1.1rem; border-color:var(--accent-coral);">❌ مخالفات: ${r.turn_fouls || 0}</span>`
                : ""
            }
          </div>

          <div style="display:flex; justify-content:center; gap:8px; flex-wrap:wrap; margin-bottom:18px;">
            ${logsHtml}
          </div>

          <div style="display:flex; justify-content:center; gap:12px; flex-wrap:wrap;">
            ${
              g.id === "taboo"
                ? `<button type="button" id="hostFoulBtn" class="btn btn-danger btn-sm">🚨 تسجيل كلمة ممنوعة (-30)</button>`
                : ""
            }
            <button type="button" id="hostEndTurnBtn" class="btn btn-ghost btn-sm">⏭️ إنهاء هذا الدور</button>
          </div>
        </div>
      `;
    }

    return `
      ${renderTeamScoresBanner(s)}
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap;">
          <div style="display:flex; align-items:center; gap:10px;">
            <span class="glass-pill">${g.icon} ${esc(g.title)}</span>
            <span class="glass-pill">الجولة ${s.current_round} / ${s.total_rounds}</span>
          </div>
          <div style="display:flex; align-items:center; gap:10px;">
            <span id="timerVal" class="timer-badge">${Math.ceil(s.remaining_seconds)}ث</span>
            <button type="button" id="hostNextBtn" class="btn btn-ghost btn-sm">إنهاء الوقت ⏭️</button>
          </div>
        </div>
        <div class="timer-wrap">
          <div id="timerBar" class="timer-bar" style="width: 100%;"></div>
        </div>
        ${bodyHtml}
      </div>
    `;
  }

  function renderRoundResult(s) {
    const res = s.last_result || {};
    let revealHtml = "";

    if (res.type === "trivia") {
      const items = (res.details || [])
        .map(
          (d) =>
            `<span class="glass-pill" style="border-color:${d.correct ? "var(--accent-emerald)" : "var(--accent-coral)"}">
              ${esc(d.avatar)} ${esc(d.name)} ${d.correct ? `+${d.pts} ✅` : "❌"}
            </span>`
        )
        .join("");
      revealHtml = `
        <div style="text-align:center; margin-bottom:20px;">
          <div style="color: var(--text-muted); margin-bottom:6px;">${esc(res.question)}</div>
          <div class="glass-pill" style="font-size:1.3rem; border-color:var(--accent-emerald); background:rgba(16,185,129,0.2); padding:10px 22px;">
            ✅ الإجابة الصحيحة: ${esc(res.correct_option)}
          </div>
          <div style="margin-top:14px; display:flex; flex-wrap:wrap; justify-content:center; gap:8px;">${items}</div>
        </div>
      `;
    } else if (res.type === "number_guess") {
      const rows = (res.details || [])
        .map(
          (d) => `
          <div class="leader-row ${d.winner ? "top1" : ""}">
            <div>${esc(d.avatar)} <strong>${esc(d.name)}</strong> — خمن: <strong>${d.guess}</strong> (الفرق: ${d.diff})</div>
            <div style="font-weight:800; color:var(--accent-gold);">+${d.pts}</div>
          </div>`
        )
        .join("");
      revealHtml = `
        <div style="text-align:center; margin-bottom:18px;">
          <div style="color:var(--text-muted); margin-bottom:6px;">${esc(res.question)}</div>
          <div class="glass-pill" style="font-size:1.35rem; border-color:var(--accent-gold); background:rgba(251,191,36,0.18); padding:10px 22px;">
            🎯 الإجابة الحقيقية: ${res.answer} ${esc(res.unit)}
          </div>
        </div>
        <div class="leader-list" style="margin-bottom:20px;">${rows || '<div style="text-align:center;color:var(--text-muted);">لم يرسل أحد تخميناً.</div>'}</div>
      `;
    } else if (res.type === "family_vote") {
      const maxVotes = Math.max(1, ...(res.vote_bars || []).map((v) => v.votes));
      const bars = (res.vote_bars || [])
        .map(
          (v) => `
          <div style="margin-bottom: 10px;">
            <div style="display:flex; justify-content:space-between; font-weight:700;">
              <span>${esc(v.avatar)} ${esc(v.name)} ${v.is_winner ? "👑" : ""}</span>
              <span>${v.votes} أصوات</span>
            </div>
            <div class="vote-bar-track">
              <div class="vote-bar-fill" style="width:${Math.round((v.votes / maxVotes) * 100)}%"></div>
            </div>
          </div>`
        )
        .join("");
      revealHtml = `
        <div style="margin-bottom:20px;">
          <h3 style="text-align:center; margin-top:0;">${esc(res.prompt)}</h3>
          ${
            res.majority_names && res.majority_names.length
              ? `<div style="text-align:center; margin-bottom:14px;"><span class="glass-pill" style="border-color:var(--accent-gold);">👑 اختيار الأغلبية: ${esc(res.majority_names.join(" و "))} (+100 لمن وافق الأغلبية)</span></div>`
              : ""
          }
          ${bars}
        </div>
      `;
    } else if (res.type === "taboo" || res.type === "charades") {
      const logs = (res.logs || [])
        .map((l) => {
          const icon = l.status === "correct" ? "✅" : l.status === "skip" ? "⏭️" : "❌";
          const by = l.guesser ? ` (خمّنها: ${esc(l.guesser)})` : "";
          return `<div class="leader-row"><span>${icon} <strong>${esc(l.card)}</strong> — ${esc(l.actor)}${by}</span></div>`;
        })
        .join("");
      revealHtml = `
        <div style="margin-bottom:20px;">
          <h3 style="text-align:center; margin-top:0;">ملخص البطاقات</h3>
          <div class="leader-list">${logs || '<div style="text-align:center;color:var(--text-muted);">لم يتم تسجيل بطاقات في هذه الجولة.</div>'}</div>
        </div>
      `;
    }

    const lbRows = s.leaderboard
      .map(
        (p, idx) => `
        <div class="leader-row ${idx === 0 ? "top1" : ""}">
          <div style="display:flex; align-items:center; gap:10px;">
            <span style="font-weight:900; width:24px;">#${idx + 1}</span>
            <span style="font-size:1.35rem;">${esc(p.avatar)}</span>
            <strong>${esc(p.name)}</strong>
            ${s.mode === "teams" ? `<span class="glass-pill" style="font-size:0.75rem;">${p.team === "A" ? esc(s.team_names.A) : esc(s.team_names.B)}</span>` : ""}
          </div>
          <div style="display:flex; align-items:center; gap:12px;">
            ${p.round_delta ? `<span style="color:${p.round_delta > 0 ? "var(--accent-emerald)" : "var(--accent-coral)"}; font-weight:800;">${p.round_delta > 0 ? "+" : ""}${p.round_delta}</span>` : ""}
            <span style="font-size:1.25rem; font-weight:900;">${p.score}</span>
          </div>
        </div>`
      )
      .join("");

    const isLast = s.current_round >= s.total_rounds;
    return `
      ${renderTeamScoresBanner(s)}
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px;">
          <h2 style="margin:0;">نتيجة الجولة ${s.current_round} من ${s.total_rounds}</h2>
          <button type="button" id="hostNextBtn" class="btn btn-success">
            ${isLast ? "عرض التتويج النهائي 🏆" : "الجولة التالية ➡️"}
          </button>
        </div>
        ${revealHtml}
        <h3 style="margin: 10px 0;">الترتيب الحالي</h3>
        <div class="leader-list">${lbRows}</div>
      </div>
    `;
  }

  function renderGameOver(s) {
    let headline = "";
    if (s.mode === "teams") {
      const a = s.team_scores.A;
      const b = s.team_scores.B;
      if (a > b) headline = `🏆 الفائز: ${esc(s.team_names.A)} (${a} مقابل ${b})`;
      else if (b > a) headline = `🏆 الفائز: ${esc(s.team_names.B)} (${b} مقابل ${a})`;
      else headline = `🤝 تعادل رائع بين الفريقين (${a} - ${b})!`;
    } else if (s.leaderboard.length) {
      const w = s.leaderboard[0];
      headline = `👑 بطل السهرة: ${esc(w.avatar)} ${esc(w.name)} برصيد ${w.score} نقطة!`;
    }

    const top3 = s.leaderboard
      .slice(0, 3)
      .map((p, idx) => {
        const medals = ["🥇", "🥈", "🥉"];
        return `
          <div class="podium-card ${idx === 0 ? "first" : ""}">
            <div style="font-size: 2.3rem;">${medals[idx]}</div>
            <div style="font-size: 2.6rem; margin: 6px 0;">${esc(p.avatar)}</div>
            <div style="font-size: 1.25rem; font-weight: 900;">${esc(p.name)}</div>
            <div style="font-size: 1.5rem; font-weight: 900; color: var(--accent-gold); margin-top: 6px;">${p.score} نقطة</div>
          </div>
        `;
      })
      .join("");

    const rest = s.leaderboard
      .map(
        (p, idx) => `
        <div class="leader-row">
          <div>#${idx + 1} ${esc(p.avatar)} <strong>${esc(p.name)}</strong></div>
          <div style="font-weight:900;">${p.score} نقطة</div>
        </div>`
      )
      .join("");

    return `
      ${renderTeamScoresBanner(s)}
      <div class="card" style="text-align:center;">
        <div style="font-size: 3.5rem;">🎊🏆🎉</div>
        <h1 style="margin: 8px 0 18px; font-size: 2rem;">${headline}</h1>
        <div class="podium-grid">${top3}</div>
        <h3 style="text-align:right; margin-top:20px;">جدول النتائج الكامل</h3>
        <div class="leader-list" style="margin-bottom:24px;">${rest}</div>
        <div style="display:flex; justify-content:center; gap:12px; flex-wrap:wrap;">
          <button type="button" id="playAgainBtn" class="btn btn-success btn-lg" style="width:auto;">🔄 لعب مرة أخرى بنفس اللاعبين</button>
          <button type="button" id="newRoomBtn" class="btn btn-ghost">🏠 غرفة جديدة (مسح اللاعبين)</button>
        </div>
      </div>
    `;
  }

  function wireEvents(s) {
    if (s.phase === "lobby") {
      document.getElementById("copyUrlBtn")?.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(s.join_url);
          showError("تم نسخ رابط الانضمام! شاركه مع العائلة.");
        } catch (_) {}
      });

      document.querySelectorAll("[data-mode]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await postJson("/api/host/settings", { mode: btn.dataset.mode });
          } catch (e) {
            showError(e.message);
          }
        });
      });

      document.querySelectorAll("[data-rounds]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await postJson("/api/host/settings", { total_rounds: Number(btn.dataset.rounds) });
          } catch (e) {
            showError(e.message);
          }
        });
      });

      document.querySelectorAll("[data-toggle-game]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const gid = btn.dataset.toggleGame;
          let next = [...s.enabled_games];
          if (next.includes(gid)) {
            if (next.length <= 1) {
              showError("يجب تفعيل نوع تحدي واحد على الأقل.");
              return;
            }
            next = next.filter((x) => x !== gid);
          } else {
            next.push(gid);
          }
          try {
            await postJson("/api/host/settings", { enabled_games: next });
          } catch (e) {
            showError(e.message);
          }
        });
      });

      document.getElementById("saveTeamNamesBtn")?.addEventListener("click", async () => {
        const a = document.getElementById("teamNameA")?.value || "";
        const b = document.getElementById("teamNameB")?.value || "";
        try {
          await postJson("/api/host/settings", { team_names: { A: a, B: b } });
        } catch (e) {
          showError(e.message);
        }
      });

      document.getElementById("autoBalanceBtn")?.addEventListener("click", async () => {
        try {
          await postJson("/api/host/settings", { auto_balance_teams: true });
        } catch (e) {
          showError(e.message);
        }
      });

      document.querySelectorAll("[data-swap-team]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await postJson("/api/host/settings", {
              assign_team: { player_id: btn.dataset.swapTeam, team: btn.dataset.nextTeam },
            });
          } catch (e) {
            showError(e.message);
          }
        });
      });

      document.querySelectorAll("[data-kick]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await postJson("/api/host/kick", { player_id: btn.dataset.kick });
          } catch (e) {
            showError(e.message);
          }
        });
      });

      document.getElementById("startGameBtn")?.addEventListener("click", async () => {
        ensureAudio();
        try {
          await postJson("/api/host/start", {});
        } catch (e) {
          showError(e.message);
        }
      });
    } else {
      document.getElementById("hostNextBtn")?.addEventListener("click", async () => {
        try {
          await postJson("/api/host/next", {});
        } catch (e) {
          showError(e.message);
        }
      });
      document.getElementById("hostEndTurnBtn")?.addEventListener("click", async () => {
        try {
          await postJson("/api/actor/action", { action: "end_turn" });
        } catch (e) {
          showError(e.message);
        }
      });
      document.getElementById("hostFoulBtn")?.addEventListener("click", async () => {
        beep(220, 0.2, "sawtooth");
        try {
          await postJson("/api/actor/action", { action: "foul" });
        } catch (e) {
          showError(e.message);
        }
      });
      document.getElementById("playAgainBtn")?.addEventListener("click", async () => {
        try {
          await postJson("/api/host/reset", { keep_players: true });
        } catch (e) {
          showError(e.message);
        }
      });
      document.getElementById("newRoomBtn")?.addEventListener("click", async () => {
        try {
          const res = await postJson("/api/host/reset", { keep_players: false });
          if (res.room_code && res.host_token) {
            roomCode = res.room_code;
            hostToken = res.host_token;
            localStorage.setItem("fn_host_room", roomCode);
            localStorage.setItem("fn_host_token", hostToken);
            window.history.replaceState({}, "", `/host?room=${encodeURIComponent(roomCode)}`);
            lastVersion = -1;
            connectHostSSE();
            await fetchHostState();
          }
        } catch (e) {
          showError(e.message);
        }
      });
    }
  }

  function applyState(newState) {
    state = newState;
    timerSyncedAt = performance.now();
    timerBaseRemaining = newState.remaining_seconds || 0;
    if (newState.phase === "round_intro") {
      timerDuration = 4.5;
    } else if (newState.current_game) {
      timerDuration = newState.current_game.duration || 25;
    }

    if (newState.version === lastVersion) return;

    // Sound cues on transitions
    if (newState.phase === "lobby" && newState.players.length > lastPlayerCount) {
      beep(740, 0.1, "sine");
    }
    if (newState.phase !== lastPhase) {
      if (newState.phase === "playing") beep(880, 0.14, "triangle");
      if (newState.phase === "round_result") beep(660, 0.18, "triangle");
      if (newState.phase === "game_over") fanfare();
    }

    lastVersion = newState.version;
    lastPhase = newState.phase;
    lastPlayerCount = newState.players.length;

    if (newState.phase === "lobby") {
      resetRoomBtn.classList.add("hidden");
    } else {
      resetRoomBtn.classList.remove("hidden");
    }

    // Avoid wiping active team input while typing unless phase changed
    const activeId = document.activeElement?.id;
    if (newState.phase === "lobby" && (activeId === "teamNameA" || activeId === "teamNameB")) {
      return;
    }

    if (newState.phase === "lobby") root.innerHTML = renderLobby(newState);
    else if (newState.phase === "round_intro") root.innerHTML = renderRoundIntro(newState);
    else if (newState.phase === "playing") root.innerHTML = renderPlaying(newState);
    else if (newState.phase === "round_result") root.innerHTML = renderRoundResult(newState);
    else if (newState.phase === "game_over") root.innerHTML = renderGameOver(newState);

    wireEvents(newState);
  }

  // Smooth countdown loop
  setInterval(() => {
    if (!state || !["round_intro", "playing"].includes(state.phase)) return;
    const elapsed = (performance.now() - timerSyncedAt) / 1000;
    const rem = Math.max(0, timerBaseRemaining - elapsed);
    const valEl = document.getElementById("timerVal");
    const barEl = document.getElementById("timerBar");
    if (valEl) valEl.textContent = `${Math.ceil(rem)}ث`;
    if (barEl) {
      const pct = Math.max(0, Math.min(100, (rem / timerDuration) * 100));
      barEl.style.width = `${pct}%`;
    }
  }, 150);

  async function fetchHostState() {
    if (!roomCode) return;
    try {
      const res = await fetch(`/api/state?role=host&room=${encodeURIComponent(roomCode)}`);
      if (res.ok) {
        const data = await res.json();
        if (data.room_found === false) return;
        connStatus.textContent = "🟢 متصل";
        applyState(data);
      }
    } catch (_) {
      connStatus.textContent = "🟡 إعادة الاتصال...";
    }
  }

  function connectHostSSE() {
    if (hostES) {
      hostES.close();
      hostES = null;
    }
    if (!window.EventSource || !roomCode) return;
    hostES = new EventSource(`/api/events?role=host&room=${encodeURIComponent(roomCode)}`);
    hostES.onmessage = (ev) => {
      connStatus.textContent = "🟢 متصل";
      try {
        applyState(JSON.parse(ev.data));
      } catch (_) {}
    };
    hostES.onerror = () => {
      connStatus.textContent = "🟡 إعادة الاتصال...";
    };
  }

  async function init() {
    try {
      const claim = await fetch("/api/host/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room_code: roomCode, host_token: hostToken }),
      }).then((r) => r.json());
      if (claim.host_token && claim.room_code) {
        hostToken = claim.host_token;
        roomCode = claim.room_code;
        localStorage.setItem("fn_host_token", hostToken);
        localStorage.setItem("fn_host_room", roomCode);
        window.history.replaceState({}, "", `/host?room=${encodeURIComponent(roomCode)}`);
      }
    } catch (e) {
      showError("تعذر الاتصال بالخادم.");
    }

    await fetchHostState();
    connectHostSSE();
    setInterval(fetchHostState, 2500);
  }

  init();
})();
