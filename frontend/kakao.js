// 카카오 JavaScript SDK(2.8.4)를 board.html에서 먼저 불러온 뒤 사용해요.
// JavaScript 키는 서버(.env의 KAKAO_JS_KEY)에서 받아와서, 소스에 키를 적지 않아요.
let kakaoReady = null;

function initKakao() {
  if (!kakaoReady) {
    kakaoReady = (async () => {
      if (typeof Kakao === "undefined") return false;
      try {
        const { kakao_js_key } = await api("/api/config");
        if (!kakao_js_key) return false;
        if (!Kakao.isInitialized()) Kakao.init(kakao_js_key);
        return true;
      } catch {
        return false;
      }
    })();
  }
  return kakaoReady;
}

// 모집글을 카카오톡 피드 메시지로 공유해요.
async function sharePost(post) {
  if (!(await initKakao())) {
    alert("카카오 공유를 쓸 수 없어요. backend/.env의 KAKAO_JS_KEY와 사이트 도메인 등록을 확인하세요.");
    return;
  }
  const link = {
    mobileWebUrl: `${location.origin}/board.html?post=${post.id}`,
    webUrl: `${location.origin}/board.html?post=${post.id}`,
  };
  const buttons = [{ title: "모집글 보기", link }];
  if (post.kakao_url) {
    buttons.push({ title: "오픈채팅 참여", link: { mobileWebUrl: post.kakao_url, webUrl: post.kakao_url } });
  }
  try {
    Kakao.Share.sendDefault({
      objectType: "feed",
      content: {
        title: `[${post.role}] ${post.title}`,
        description: post.content.slice(0, 100),
        imageUrl: post.author_github
          ? `https://github.com/${encodeURIComponent(post.author_github)}.png?size=200`
          : "https://github.com/github.png?size=200",
        link,
      },
      buttons,
    });
  } catch (err) {
    alert("카카오 공유에 실패했어요: " + (err.message || err));
  }
}
