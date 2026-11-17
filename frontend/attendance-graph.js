async function renderAttendanceGraph(container, identity) {
  container.replaceChildren(el("p", "출석 잔디를 불러오는 중...", "muted"));
  try {
    const data = await api(`/api/attendance/graph/${encodeURIComponent(identity)}`);
    const heading = el("p", `${data.start} ~ ${data.end} · 한국 시간 기준`, "muted");
    const grid = el("div", undefined, "attendance-grid");
    grid.setAttribute("aria-label", "최근 30일 출석 잔디");
    const first = new Date(`${data.start}T00:00:00Z`).getUTCDay();
    for (let i = 0; i < first; i++) {
      const blank = el("span", undefined, "attendance-blank");
      blank.setAttribute("aria-hidden", "true");
      grid.append(blank);
    }
    data.days.forEach((day) => {
      const types = [];
      if (day.manual) types.push("직접 인증");
      if (day.github) types.push("GitHub Push");
      if (day.github_unknown) types.push("GitHub 기록 확인 불가");
      if (!types.length) types.push("확인된 출석 없음");
      const label = `${day.date}: ${types.join(", ")}`;
      const square = el("span", undefined, "attendance-cell");
      if (day.manual || day.github) square.classList.add(day.manual && day.github ? "attendance-both" : "attendance-present");
      else if (day.github_unknown) square.classList.add("attendance-unknown");
      square.title = label;
      square.tabIndex = 0;
      square.setAttribute("aria-label", label);
      square.addEventListener("focus", () => { detail.textContent = label; });
      square.addEventListener("mouseenter", () => { detail.textContent = label; });
      grid.append(square);
    });
    const detail = el("p", "칸에 마우스를 올리거나 키보드로 선택하면 날짜와 인증 방법을 볼 수 있어요.", "muted");
    const explanation = el("p", "초록: 출석 확인 · 회색: 확인된 출석 없음 · 빗금: GitHub 확인 불가", "muted");
    container.replaceChildren(heading, grid, detail, explanation);
    if (data.github_status === "not_linked") {
      container.append(el("p", "GitHub 로그인 또는 내 프로필의 GitHub 인증 연결을 사용해야 공개 Push가 포함돼요. 직접 입력한 아이디는 연결되지 않아요.", "muted"));
    } else if (data.github_status === "partial") {
      container.append(el("p", "GitHub 활동이 300개를 넘어 일부 날짜는 확인할 수 없어요.", "msg error"));
    } else if (data.github_status === "error") {
      container.append(el("p", "GitHub 활동을 불러오지 못했어요. 직접 인증은 표시되며 나머지 날짜는 확인 불가예요. 잠시 후 다시 시도해 주세요.", "msg error"));
    }
    if (data.github_status !== "not_linked") {
      container.append(el("p", "GitHub 공개 Push만 포함되며 반영이 지연될 수 있어요. 비공개 활동은 표시되지 않아요.", "muted"));
    }
  } catch (err) {
    container.replaceChildren(el("p", err.message, "msg error"));
  }
}
