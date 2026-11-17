// 화면과 API를 같은 서버(FastAPI)가 서빙하므로 같은 주소를 써요. (파일을 직접 열면 동작하지 않아요)
const API = "";

const $ = (id) => document.getElementById(id);

// 화면에 넣을 글자는 textContent로만 넣어서 악성 HTML(XSS)을 막아요.
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function validGithubId(id) {
  return /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/.test(id);
}

// method/body/headers를 넘기면 POST, PUT, DELETE도 보낼 수 있어요.
async function api(path, { method = "GET", body, headers = {} } = {}) {
  const options = { method, headers: { ...headers } };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(API + path, options);
  } catch {
    throw new Error("백엔드 서버에 연결할 수 없어요. uvicorn이 켜져 있는지 확인하세요.");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    // 입력 검증 실패(422)는 detail이 배열이라 일반 문구로 바꿔요.
    const detail = typeof data.detail === "string" ? data.detail : "입력값을 확인해 주세요.";
    throw new Error(detail);
  }
  return data;
}

// ---------- 로그인 상태 ----------
// me는 로그인 사용자 식별자이며 GitHub 사용자와 로컬 사용자를 구분해요.
let me = null;

async function loadMe() {
  try {
    me = (await api("/api/auth/me")).login;
  } catch {
    me = null;
  }
  renderAuth();
}

function renderAuth() {
  const header = document.querySelector(".header-inner");
  if (!header) return;
  let box = $("auth");
  if (!box) {
    box = el("div", undefined, "auth");
    box.id = "auth";
    header.append(box);
  }
  box.replaceChildren();

  if (me) {
    const profile = el("a", "내 프로필", "link");
    profile.href = `profile.html?account=${encodeURIComponent(me)}`;
    const out = el("button", "로그아웃", "small ghost");
    out.addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
        location.reload();
      } catch (err) {
        alert(err.message);
      }
    });
    box.append(profile, out);
  } else {
    const page = location.pathname.split("/").pop() || "index.html";
    const login = el("a", "GitHub로 로그인", "login-btn");
    login.href = `/api/auth/login?next=${encodeURIComponent(page)}`;
    const localLogin = el("a", "로그인 / 회원가입", "link");
    localLogin.href = `account.html?next=${encodeURIComponent(page)}`;
    box.append(localLogin, login);
  }
}

const meReady = loadMe();

function formatDate(iso) {
  return new Date(iso).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" });
}
