# Discord 비공개 채널 설정

모집글을 작성할 때 Discord 채널 생성 여부를 선택할 수 있습니다.
참여자는 사이트에 GitHub로 로그인한 뒤 Discord 인증을 마쳐야 합니다.
인증을 허용하면 앱이 참가자의 Discord 계정을 지정된 서버에 가입시키고,
해당 비공개 채널에 접근 권한을 부여합니다. 작성자도 참여 버튼으로 인증해야 합니다.

## Discord 개발자 설정

1. Discord Developer Portal에서 봇이 속한 **같은 앱**의 OAuth2 설정을 엽니다.
2. Redirects에 `https://jandistudy.onrender.com/api/discord/callback`을 등록하고 저장합니다.
   로컬에서도 사용하려면 `http://localhost:8000/api/discord/callback`도 추가합니다.
3. 앱의 Client ID와 Client Secret, Bot 탭의 봇 토큰, Discord 서버 ID를 준비합니다.
   봇은 해당 서버에 설치되어 있어야 합니다.
4. 봇에 채널 관리(Manage Channels), 역할/권한 관리(Manage Roles),
   채널 보기(View Channels), 메시지 보내기(Send Messages), 메시지 기록 보기(Read Message History),
   초대 만들기(Create Instant Invite) 권한이 있어야 합니다.
   서버의 다른 역할이나 채널 제한에 따라 추가 권한 설정이 필요할 수 있습니다.

## 서버 설정

로컬에서는 `backend/.env`, Render에서는 서비스의 Environment에 다음 값을 설정합니다.
비밀 값은 GitHub 저장소나 다른 사람에게 공개하지 마세요.

```text
DISCORD_CLIENT_ID=Discord 앱의 Client ID
DISCORD_CLIENT_SECRET=Discord 앱의 Client Secret
DISCORD_BOT_TOKEN=봇 토큰
DISCORD_GUILD_ID=Discord 서버 ID
```

`BASE_URL`은 실제 접속 주소와 일치해야 합니다. 로컬은 `http://localhost:8000`,
Render는 `https://jandistudy.onrender.com`입니다. 설정 후 서비스를 다시 시작하거나
재배포하세요. 앱 코드 변경도 GitHub에 올려야 Render에 반영됩니다.

## 확인과 제한

- 글 작성 화면에서 Discord 채널을 선택해 저장하고, 글의 **Discord 채널 참여**로 인증합니다.
- 채널 생성이 실패하면 글은 저장되며 작성자에게 재시도 버튼이 표시됩니다.
  생성 결과가 불확실할 때는 기존 채널을 찾아 중복 생성을 방지합니다.
  찾지 못하는 경우 서버 관리자가 Discord 채널 상태를 직접 확인해야 합니다.
- 채널 생성이 Discord에서 403으로 거부되면 서버 로그의
  `Discord bot guild permissions` 항목에서 봇의 서버 역할 기준 권한을 확인할 수 있습니다.
  `True`는 권한 있음, `False`는 없음이며 `unavailable`은 진단 실패입니다.
  이 결과는 채널별 덮어쓰기나 역할 계층까지 보장하지 않습니다.
- 채널은 서버 소유자와 관리자 권한이 있는 사용자에게도 보입니다.
  가입한 모든 사이트 사용자가 참여 버튼으로 채널에 접근할 수 있으며, 별도 승인 기능은 없습니다.
- 글을 삭제해도 Discord 채널과 그 대화 내용은 삭제하지 않습니다.
- 테스트용 Render 인스턴스의 SQLite 데이터는 재배포나 재시작 시 사라질 수 있습니다.
  Discord의 채널은 별도로 남으므로 관리자가 직접 정리해야 할 수 있습니다.
- Discord 계정 인증과 API를 실제 서버에 적용하기 전에는 운영에 사용하지 마세요.
