(() => {
  const root = document.getElementById("playerRoot");
  const errBox = document.getElementById("playerError");
  const connBadge = document.getElementById("playerConn");

  const params = new URLSearchParams(window.location.search);
  const urlRoom = params.get("room") || "";

  let roomCode = urlRoom || localStorage.getItem("fn_player_room") || "";
  let playerToken = localStorage.getItem("fn_player_token") || "";
  let selectedAvatar = localStorage.getItem("fn_player_avatar") || "🦁";
  let state = null;
  let lastVersion = -1;
  let pickingGuesser = false;
  let joinRendered = false;
  let eventSource = null;

  function showError(msg) {
    if (!msg) {
      errBox.classList.add("hidden");
      return;
    }
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
    setTimeout(() => errBox.classList.add("hidden"), 4500);
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ room_code: roomCode, token: playerToken, ...body }),
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || "تعذر تنفيذ العملية");
    }
    return data;
  }

  function renderJoinForm(s) {
    const avatars = (s && s.avatars) || ["🦁", "🦊", "🐼", "🐨", "🐸", "🦉", "🐙", "🦄", "🐯", "🐝", "🌟", "🚀"];
    if (!avatars.includes(selectedAvatar)) selectedAvatar = avatars[0];

    const avatarBtns = avatars
      .map(
        (av) =>
          `<button type="button" class="avatar-btn ${av === selectedAvatar ? "active" : ""}" data-av="${esc(av)}">${esc(av)}</button>`
      )
      .join("");

    root.innerHTML = `
      <div class="card" style="margin:auto 0;">
        <h2 style="margin:0 0 6px; font-size:1.5rem; text-align:center;">انضم للعبة! 📱</h2>
        <p style="margin:0 0 18px; text-align:center; color:var(--text-muted); font-size:0.95rem;">
          أدخل رمز الغرفة الظاهر على الشاشة الرئيسية واسمك
        </p>

        <form id="joinForm" style="display:flex; flex-direction:column; gap:14px;">
          <div>
            <label class="label" for="roomInput">رمز الغرفة (4 أرقام)</label>
            <input id="roomInput" class="input-field" inputmode="numeric" maxlength="6" placeholder="مثال: 4821" value="${esc(urlRoom || roomCode)}" required style="text-align:center; font-size:1.4rem; font-weight:900; letter-spacing:4px; direction:ltr;" />
          </div>

          <div>
            <label class="label" for="nameInput">اسمك</label>
            <input id="nameInput" class="input-field" maxlength="20" placeholder="اكتب اسمك هنا..." required />
          </div>

          <div>
            <span class="label">اختر شخصيتك</span>
            <div class="avatar-grid">${avatarBtns}</div>
          </div>

          <button type="submit" class="btn btn-success btn-lg" style="margin-top:6px;">دخول الغرفة 🚀</button>
        </form>
      </div>
    `;

    root.querySelectorAll("[data-av]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedAvatar = btn.dataset.av;
        localStorage.setItem("fn_player_avatar", selectedAvatar);
        root.querySelectorAll("[data-av]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
      });
    });

    document.getElementById("joinForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const enteredRoom = document.getElementById("roomInput").value.trim();
      const name = document.getElementById("nameInput").value.trim();
      try {
        const res = await postJson("/api/join", {
          room_code: enteredRoom,
          name,
          avatar: selectedAvatar,
        });
        roomCode = res.room_code || enteredRoom;
        playerToken = res.token;
        localStorage.setItem("fn_player_room", roomCode);
        localStorage.setItem("fn_player_token", playerToken);
        window.history.replaceState({}, "", `/play?room=${encodeURIComponent(roomCode)}`);
        joinRendered = false;
        connectSSE();
        await fetchPlayerState();
      } catch (err) {
        showError(err.message);
      }
    });
  }

  function renderPlayerHeader(s) {
    const me = s.me;
    const teamPill =
      s.mode === "teams"
        ? `<span class="glass-pill" style="font-size:0.78rem; border-color:${me.team === "A" ? "var(--team-a)" : "var(--team-b)"};">${esc(s.team_names[me.team])}</span>`
        : "";
    return `
      <div class="card" style="padding:14px 16px; margin-bottom:14px; display:flex; justify-content:space-between; align-items:center; gap:10px;">
        <div style="display:flex; align-items:center; gap:10px; min-width:0;">
          <span style="font-size:1.8rem;">${esc(me.avatar)}</span>
          <div style="min-width:0;">
            <div style="font-weight:900; font-size:1.05rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(me.name)}</div>
            <div style="display:flex; gap:6px; align-items:center; margin-top:2px;">${teamPill}</div>
          </div>
        </div>
        <div style="text-align:left;">
          <div style="font-size:0.75rem; color:var(--text-muted);">نقاطك</div>
          <div style="font-size:1.35rem; font-weight:900; color:var(--accent-gold);">${me.score}</div>
        </div>
      </div>
    `;
  }

  function renderLobbyView(s) {
    const me = s.me;
    const teamPicker =
      s.mode === "teams"
        ? `
        <div style="margin-top: 18px;">
          <span class="label" style="text-align:center;">اختر فريقك</span>
          <div class="segmented">
            <button type="button" class="seg-btn team-a ${me.team === "A" ? "active" : ""}" data-pick-team="A">
              ${esc(s.team_names.A)}
            </button>
            <button type="button" class="seg-btn team-b ${me.team === "B" ? "active" : ""}" data-pick-team="B">
              ${esc(s.team_names.B)}
            </button>
          </div>
        </div>
      `
        : `<div class="glass-pill" style="margin-top:14px;">النظام الحالي: فردي (كل لاعب لحاله)</div>`;

    return `
      ${renderPlayerHeader(s)}
      <div class="card" style="text-align:center; flex:1; display:flex; flex-direction:column; justify-content:center;">
        <div style="font-size:3rem; margin-bottom:8px;">⏳✨</div>
        <h2 style="margin:0 0 8px;">أنت جاهز للعب!</h2>
        <p style="margin:0; color:var(--text-muted);">بانتظار المضيف لبدء اللعبة من الشاشة الرئيسية.</p>
        <div style="margin-top:14px;">
          <span class="glass-pill">👥 اللاعبون بالغرفة: ${s.players.length} / ${s.max_players}</span>
        </div>
        ${teamPicker}
        <button type="button" id="leaveBtn" class="btn btn-ghost btn-sm" style="margin:24px auto 0;">🚪 مغادرة الغرفة</button>
      </div>
    `;
  }

  function renderIntroView(s) {
    const g = s.current_game;
    return `
      ${renderPlayerHeader(s)}
      <div class="card" style="text-align:center; flex:1; display:flex; flex-direction:column; justify-content:center;">
        <div class="glass-pill" style="margin:0 auto 14px;">الجولة ${s.current_round} من ${s.total_rounds}</div>
        <div style="font-size:4rem; margin-bottom:10px;">${g.icon}</div>
        <h2 style="margin:0 0 10px; font-size:1.7rem;">${esc(g.title)}</h2>
        <p style="margin:0; color:var(--text-muted); font-size:1.05rem;">${esc(g.description)}</p>
      </div>
    `;
  }

  function renderPlayingView(s) {
    const g = s.current_game;
    const r = s.round || {};
    const me = s.me;
    const letters = ["أ", "ب", "ج", "د"];

    if (g.id === "trivia") {
      const myChoice = r.my_choice;
      const locked = myChoice !== null && myChoice !== undefined;
      const btns = (r.options || [])
        .map((opt, idx) => {
          let cls = `trivia-opt c${idx}`;
          if (locked) cls += myChoice === idx ? " selected" : " dimmed";
          return `
            <button type="button" class="${cls}" data-trivia-opt="${idx}" ${locked ? "disabled" : ""}>
              <span class="opt-letter">${letters[idx]}</span>
              <span>${esc(opt)}</span>
            </button>
          `;
        })
        .join("");
      return `
        ${renderPlayerHeader(s)}
        <div class="card" style="flex:1;">
          <div style="font-size:0.9rem; color:var(--text-muted); margin-bottom:8px;">${esc(r.category)}</div>
          <h3 style="margin:0 0 14px; font-size:1.25rem; line-height:1.5;">${esc(r.question)}</h3>
          <div style="display:flex; flex-direction:column; gap:12px;">${btns}</div>
          ${locked ? `<div class="glass-pill" style="margin-top:16px; width:100%; justify-content:center; border-color:var(--accent-emerald);">✅ تم تثبيت إجابتك! بانتظار البقية...</div>` : ""}
        </div>
      `;
    }

    if (g.id === "number_guess") {
      const sent = r.my_guess !== null && r.my_guess !== undefined;
      return `
        ${renderPlayerHeader(s)}
        <div class="card" style="flex:1; display:flex; flex-direction:column; justify-content:center;">
          <h3 style="margin:0 0 16px; text-align:center; line-height:1.5;">${esc(r.question)}</h3>
          ${
            sent
              ? `<div style="text-align:center; padding:24px 0;">
                   <div style="font-size:3rem;">✅</div>
                   <div style="font-size:1.2rem; font-weight:800; margin-top:8px;">تم إرسال تخمينك: ${r.my_guess}</div>
                   <div style="color:var(--text-muted); margin-top:6px;">بانتظار بقية اللاعبين...</div>
                 </div>`
              : `<form id="numForm" style="display:flex; flex-direction:column; gap:14px;">
                   <input id="numInput" class="input-field" type="number" step="any" inputmode="decimal" placeholder="اكتب الرقم هنا..." required style="text-align:center; font-size:1.8rem; font-weight:900; direction:ltr;" />
                   <button type="submit" class="btn btn-success btn-lg">إرسال التخمين 🔢</button>
                 </form>`
          }
        </div>
      `;
    }

    if (g.id === "family_vote") {
      const voted = Boolean(r.my_vote);
      const cards = s.players
        .map((p) => {
          const isSelected = r.my_vote === p.id;
          return `
            <button type="button" class="player-chip" data-vote-id="${p.id}" ${voted ? "disabled" : ""} style="cursor:pointer; width:100%; text-align:right; ${isSelected ? "border:2px solid var(--accent-gold); background:rgba(251,191,36,0.2);" : ""} ${voted && !isSelected ? "opacity:0.45;" : ""}">
              <div class="p-info">
                <span class="p-avatar">${esc(p.avatar)}</span>
                <span class="p-name">${esc(p.name)}</span>
              </div>
              <span>${isSelected ? "🗳️" : "👈"}</span>
            </button>
          `;
        })
        .join("");

      return `
        ${renderPlayerHeader(s)}
        <div class="card" style="flex:1;">
          <h3 style="margin:0 0 14px; text-align:center; line-height:1.5;">${esc(r.prompt)}</h3>
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">${cards}</div>
          ${voted ? `<div class="glass-pill" style="margin-top:16px; width:100%; justify-content:center; border-color:var(--accent-emerald);">🗳️ تم تسجيل صوتك سراً!</div>` : ""}
        </div>
      `;
    }

    if (g.id === "taboo" || g.id === "charades") {
      if (r.is_actor) {
        const card = r.secret_card || {};
        const isTaboo = g.id === "taboo";
        const secretBox = isTaboo
          ? `
            <div class="secret-card">
              <div class="glass-pill">اشرح هذه الكلمة بدون نطق الممنوع:</div>
              <div class="secret-word">${esc(card.word)}</div>
              <div style="font-size:0.9rem; color:#fda4af; font-weight:800;">🚫 الكلمات الممنوعة:</div>
              <div class="forbidden-list">
                ${(card.forbidden || []).map((w) => `<span class="forbidden-pill">${esc(w)}</span>`).join("")}
              </div>
            </div>
          `
          : `
            <div class="secret-card">
              <div class="glass-pill">🎭 مثّل هذه الجملة بدون كلام (${esc(card.category || "تمثيل")})</div>
              <div class="secret-word" style="font-size:1.75rem; line-height:1.5;">${esc(card.prompt)}</div>
            </div>
          `;

        let actionPanel = "";
        if (s.mode === "teams") {
          actionPanel = `
            <div style="display:flex; flex-direction:column; gap:10px; margin-top:16px;">
              <button type="button" id="actorCorrectTeamBtn" class="btn btn-success btn-lg">✅ فريقي خمّنها! (+100)</button>
              <div style="display:grid; grid-template-columns: ${isTaboo ? "1fr 1fr" : "1fr"}; gap:10px;">
                <button type="button" id="actorSkipBtn" class="btn btn-warning" ${r.skips_left <= 0 ? "disabled" : ""}>⏭️ تخطي (${r.skips_left})</button>
                ${isTaboo ? `<button type="button" id="actorFoulBtn" class="btn btn-danger">❌ نطقت ممنوعة</button>` : ""}
              </div>
            </div>
          `;
        } else if (pickingGuesser) {
          const others = s.players.filter((p) => p.id !== me.id);
          const pickBtns = others
            .map(
              (p) => `
              <button type="button" class="player-chip" data-guesser-id="${p.id}" style="cursor:pointer;">
                <div class="p-info"><span class="p-avatar">${esc(p.avatar)}</span><span class="p-name">${esc(p.name)}</span></div>
                <span>✅</span>
              </button>`
            )
            .join("");
          actionPanel = `
            <div class="card" style="margin-top:14px; padding:14px;">
              <div style="font-weight:800; margin-bottom:10px; text-align:center;">من خمّن الإجابة الصحيحة؟</div>
              <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">${pickBtns}</div>
              <button type="button" id="cancelPickBtn" class="btn btn-ghost btn-sm" style="width:100%; margin-top:10px;">إلغاء</button>
            </div>
          `;
        } else {
          actionPanel = `
            <div style="display:flex; flex-direction:column; gap:10px; margin-top:16px;">
              <button type="button" id="openGuesserPickerBtn" class="btn btn-success btn-lg">✅ أحد خمّنها! (اختر الفائز)</button>
              <div style="display:grid; grid-template-columns: ${isTaboo ? "1fr 1fr" : "1fr"}; gap:10px;">
                <button type="button" id="actorSkipBtn" class="btn btn-warning" ${r.skips_left <= 0 ? "disabled" : ""}>⏭️ تخطي (${r.skips_left})</button>
                ${isTaboo ? `<button type="button" id="actorFoulBtn" class="btn btn-danger">❌ نطقت ممنوعة</button>` : ""}
              </div>
            </div>
          `;
        }

        return `
          ${renderPlayerHeader(s)}
          ${secretBox}
          ${actionPanel}
        `;
      }

      // Watcher / Guesser screen
      let roleHint = "";
      if (s.mode === "teams") {
        if (me.team === r.active_team) {
          roleHint = `<div class="glass-pill" style="border-color:var(--accent-emerald); background:rgba(16,185,129,0.2);">🔊 دور فريقك! خمّن بصوت عالٍ الآن!</div>`;
        } else {
          roleHint = `<div class="glass-pill" style="border-color:var(--accent-coral); background:rgba(244,63,94,0.18);">👀 دور الفريق المنافس — ${g.id === "taboo" ? "راقب الكلمات الممنوعة!" : "استمتع بالمشاهدة!"}</div>`;
        }
      } else {
        roleHint = `<div class="glass-pill" style="border-color:var(--accent-gold);">🔊 استمع وشاهد جيداً واصرخ بالإجابة لتكسب +100!</div>`;
      }

      return `
        ${renderPlayerHeader(s)}
        <div class="card" style="text-align:center; flex:1; display:flex; flex-direction:column; justify-content:center; gap:12px;">
          <div style="font-size:3.5rem;">${esc(r.active_player_avatar || "🎤")}</div>
          <h2 style="margin:0;">دور: ${esc(r.active_player_name)}</h2>
          <div style="display:flex; justify-content:center;">${roleHint}</div>
          <div style="color:var(--text-muted); margin-top:8px;">البطاقات المحلولة في هذا الدور: <strong>${r.turn_cards_won || 0}</strong></div>
        </div>
      `;
    }

    return renderPlayerHeader(s);
  }

  function renderResultView(s) {
    const me = s.me;
    const rank = s.leaderboard.findIndex((p) => p.id === me.id) + 1;
    const delta = me.round_delta || 0;
    return `
      ${renderPlayerHeader(s)}
      <div class="card" style="text-align:center; flex:1; display:flex; flex-direction:column; justify-content:center;">
        <div style="font-size:3.2rem; margin-bottom:8px;">${delta > 0 ? "🌟" : "👏"}</div>
        <h2 style="margin:0 0 8px;">انتهت الجولة ${s.current_round}!</h2>
        <div style="font-size:1.6rem; font-weight:900; color:${delta > 0 ? "var(--accent-emerald)" : "var(--text-muted)"}; margin-bottom:14px;">
          ${delta > 0 ? `+${delta} نقطة في هذه الجولة!` : "استعد للجولة القادمة!"}
        </div>
        <div class="glass-pill" style="margin:0 auto;">ترتيبك الحالي: #${rank} من ${s.players.length}</div>
        <p style="color:var(--text-muted); margin-top:18px; font-size:0.92rem;">انظر إلى الشاشة الرئيسية للتفاصيل</p>
      </div>
    `;
  }

  function renderGameOverView(s) {
    const me = s.me;
    const rank = s.leaderboard.findIndex((p) => p.id === me.id) + 1;
    let teamMsg = "";
    if (s.mode === "teams") {
      const myScore = s.team_scores[me.team];
      const otherScore = s.team_scores[me.team === "A" ? "B" : "A"];
      if (myScore > otherScore) teamMsg = "🏆 فريقك فاز بالبطولة!";
      else if (myScore < otherScore) teamMsg = "👏 أداء رائع من فريقك!";
      else teamMsg = "🤝 تعادل مشوق بين الفريقين!";
    }
    return `
      ${renderPlayerHeader(s)}
      <div class="card" style="text-align:center; flex:1; display:flex; flex-direction:column; justify-content:center;">
        <div style="font-size:3.8rem; margin-bottom:8px;">${rank === 1 ? "👑" : "🎊"}</div>
        <h2 style="margin:0 0 8px;">انتهت السهرة!</h2>
        ${teamMsg ? `<div style="font-size:1.2rem; font-weight:800; color:var(--accent-gold); margin-bottom:10px;">${teamMsg}</div>` : ""}
        <div style="font-size:1.4rem; font-weight:900; margin-bottom:8px;">مركزك النهائي: #${rank}</div>
        <div style="color:var(--accent-gold); font-size:1.6rem; font-weight:900;">${me.score} نقطة</div>
        <p style="color:var(--text-muted); margin-top:18px; font-size:0.92rem;">بانتظار المضيف لبدء جولة جديدة...</p>
      </div>
    `;
  }

  function wirePlayerEvents(s) {
    document.getElementById("leaveBtn")?.addEventListener("click", async () => {
      try {
        await postJson("/api/leave", {});
      } catch (_) {}
      localStorage.removeItem("fn_player_token");
      localStorage.removeItem("fn_player_room");
      playerToken = "";
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      joinRendered = false;
      await fetchPlayerState();
    });

    document.querySelectorAll("[data-pick-team]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await postJson("/api/player/team", { team: btn.dataset.pickTeam });
        } catch (e) {
          showError(e.message);
        }
      });
    });

    document.querySelectorAll("[data-trivia-opt]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await postJson("/api/player/submit", { option: Number(btn.dataset.triviaOpt) });
        } catch (e) {
          showError(e.message);
        }
      });
    });

    document.getElementById("numForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const val = document.getElementById("numInput")?.value;
      try {
        await postJson("/api/player/submit", { value: val });
      } catch (err) {
        showError(err.message);
      }
    });

    document.querySelectorAll("[data-vote-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await postJson("/api/player/submit", { target_id: btn.dataset.voteId });
        } catch (e) {
          showError(e.message);
        }
      });
    });

    document.getElementById("actorCorrectTeamBtn")?.addEventListener("click", async () => {
      try {
        await postJson("/api/actor/action", { action: "correct" });
      } catch (e) {
        showError(e.message);
      }
    });

    document.getElementById("openGuesserPickerBtn")?.addEventListener("click", () => {
      pickingGuesser = true;
      renderCurrent();
    });

    document.getElementById("cancelPickBtn")?.addEventListener("click", () => {
      pickingGuesser = false;
      renderCurrent();
    });

    document.querySelectorAll("[data-guesser-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        pickingGuesser = false;
        try {
          await postJson("/api/actor/action", { action: "correct", guesser_id: btn.dataset.guesserId });
        } catch (e) {
          showError(e.message);
        }
      });
    });

    document.getElementById("actorSkipBtn")?.addEventListener("click", async () => {
      try {
        await postJson("/api/actor/action", { action: "skip" });
      } catch (e) {
        showError(e.message);
      }
    });

    document.getElementById("actorFoulBtn")?.addEventListener("click", async () => {
      try {
        await postJson("/api/actor/action", { action: "foul" });
      } catch (e) {
        showError(e.message);
      }
    });
  }

  function renderCurrent() {
    if (!state) return;
    if (!state.me) {
      if (!joinRendered) {
        renderJoinForm(state);
        joinRendered = true;
      }
      return;
    }
    joinRendered = false;

    if (state.phase === "lobby") root.innerHTML = renderLobbyView(state);
    else if (state.phase === "round_intro") root.innerHTML = renderIntroView(state);
    else if (state.phase === "playing") root.innerHTML = renderPlayingView(state);
    else if (state.phase === "round_result") root.innerHTML = renderResultView(state);
    else if (state.phase === "game_over") root.innerHTML = renderGameOverView(state);

    wirePlayerEvents(state);
  }

  function applyState(newState) {
    state = newState;
    if (!newState.me && playerToken) {
      // Token expired or room reset
      localStorage.removeItem("fn_player_token");
      playerToken = "";
    }
    if (newState.version === lastVersion && joinRendered === !newState.me) return;
    if (newState.phase !== "playing") pickingGuesser = false;
    lastVersion = newState.version;
    renderCurrent();
  }

  async function fetchPlayerState() {
    try {
      const qs = new URLSearchParams({ role: "player" });
      if (roomCode) qs.set("room", roomCode);
      if (playerToken) qs.set("token", playerToken);
      const res = await fetch(`/api/state?${qs.toString()}`);
      if (res.ok) {
        connBadge.textContent = "🟢 متصل";
        applyState(await res.json());
      }
    } catch (_) {
      connBadge.textContent = "🟡 إعادة الاتصال...";
    }
  }

  function connectSSE() {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (!window.EventSource || !roomCode || !playerToken) return;
    const qs = new URLSearchParams({ role: "player", room: roomCode, token: playerToken });
    eventSource = new EventSource(`/api/events?${qs.toString()}`);
    eventSource.onmessage = (ev) => {
      connBadge.textContent = "🟢 متصل";
      try {
        applyState(JSON.parse(ev.data));
      } catch (_) {}
    };
    eventSource.onerror = () => {
      connBadge.textContent = "🟡 إعادة الاتصال...";
    };
  }

  async function init() {
    await fetchPlayerState();
    connectSSE();
    setInterval(fetchPlayerState, 2500);
  }

  init();
})();
