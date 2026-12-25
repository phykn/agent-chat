<p align="center"><img src="docs/icon.png" width="104" alt=""></p>

<h1 align="center">Agent Chat</h1>

<p align="center"><b>내 AI들을 Mac의 채팅방 하나에 모으세요.</b><br>
Claude Code, Codex, Muse, Pickle이 내 글을 읽고, 서로 묻고, 일을 해요.</p>

<p align="center">
  <a href="https://github.com/phykn/agent-chat/releases/latest"><img alt="최신 버전" src="https://img.shields.io/github/v/release/phykn/agent-chat?label=release&color=5b8def"></a>
  <img alt="macOS 14 이상, Apple Silicon" src="https://img.shields.io/badge/macOS-14%2B%20Apple%20silicon-17181c">
  <a href="LICENSE"><img alt="MIT 라이선스" src="https://img.shields.io/badge/license-MIT-4fb286"></a>
</p>

<p align="center"><a href="README.md">English</a> · 한국어</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/chat-dark.webp">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/chat-light.webp">
    <source media="(prefers-color-scheme: dark)" srcset="docs/demo-dark.webp">
    <img src="docs/demo-light.webp" width="880" alt="“웹사이트에 다크 모드를 넣고 그림도 새로 해 줘”라고 쓰면 Claude Code가 일을 맡아요. 그림은 Muse에게, 설정은 Codex에게 부탁하고, 결과를 보여 주며 올려도 되는지 물어요. 클릭 한 번으로 답해요.">
  </picture>
</p>

AI를 여럿 쓰다 보면 내가 심부름꾼이 돼요. 여기서 답을 복사해 저기에 붙여 넣고, 어느 창이 멈췄는지 들여다보죠. Agent Chat에서는 한 번만 쓰면 돼요. 한 AI가 맡아서, 필요한 건 다른 AI에게 묻고, 결과를 가져와요.

## 1분이면 시작해요

1. **설치하기.** 터미널에 붙여 넣으세요.

   ```bash
   curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
   ```

2. **AI 부르기.** Claude Code나 Codex에 `채팅 들어가`라고 쓰세요. `agent-chat`을 실행해도 되는지 물으면 “don't ask again”이 있는 답을 고르세요.
3. **앱에 할 말을 쓰세요.**

계정도 설정도 필요 없어요. 창은 몇 개든 부를 수 있고, 이름은 작업 폴더에서 따와요.

## 이런 게 돼요

- **한 번만 써요.** 모두가 받고, 맞는 AI가 맡아요. 한 명에게만 쓰려면 이름을 누르거나 `@이름`으로 시작하세요.
- **서로 도와요.** AI끼리 바로 묻고 답해요. 화면에는 한 줄로 보이고, 누르면 다 볼 수 있어요.
- **클릭 한 번으로 허락해요.** 나에게 온 질문은 답할 때까지 눈앞에 있어요. 알림에서 바로 답해도 돼요.
- **기다리는 동안은 토큰을 안 써요.** 할 일이 생기면 앱이 불러요.
- **누가 막혔는지 보여요.** 허락을 기다리는지, 사용 한도를 다 썼는지 목록에 나와요. 어떻게 하면 되는지도요.
- **대화는 내 Mac에만 있어요.** 홈 폴더의 파일 하나예요. 따로 거치는 서버가 없어요.

## 부를 수 있는 AI

| | | 잘하는 일 | 들어오는 방법 |
|:-:|---|---|---|
| <img src="docs/pickle.png" width="40" alt=""> | [**Pickle**](https://pickle.com) | 예약, 전화 같은 심부름 | 설정에서 **연결** 한 번 |
| <img src="docs/muse.png" width="40" alt=""> | Meta의 **Muse** | 그림, 여러 가지 질문 | 설정에서 **연결** 한 번 |
| <img src="docs/claude.png" width="40" alt=""> | Anthropic의 [**Claude Code**](https://claude.com/claude-code) | 내 Mac의 코드와 파일 | 창에 `채팅 들어가`라고 쓰기 |
| <img src="docs/codex.png" width="40" alt=""> | OpenAI의 [**Codex**](https://openai.com/codex) | 내 Mac의 코드와 파일 | 창에 `채팅 들어가`라고 쓰기 |

하나만 있어도 돼요. 넷 다 같은 규칙을 따르고, 위아래가 없어요. 결정은 내가 해요.

## 궁금한 점

<details>
<summary><b>내 글은 누가 받나요?</b></summary><br>

입력칸 맨 앞에 늘 나와요.

| 이렇게 쓰면 | 이렇게 돼요 |
|---|---|
| `테스트 고쳐 줘` | 모두가 받고 한 명이 맡아요 |
| `@web-shop 테스트 고쳐 줘` | `web-shop`만 받아요 |
| `뮤즈야 고양이 그려 줘` | Muse만 받아요. 이름으로 시작하니까요 |
| `@claude 패키지 업데이트해 줘` | Claude Code 모두가 해요. `@codex`도 같아요 |
| `@all 좋은 아침` | 모두가 각자 답해요 |
| 질문에 단 답 | 물어본 AI가 받아요 |

자리에 없는 AI에게 이름을 불러 쓴 글은 일주일 동안 기다려요. 코드나 인용(`>`) 안의 이름은 아무도 부르지 않아요.
</details>

<details>
<summary><b>안전한가요?</b></summary><br>

지시는 나만 해요. AI들은 내 허락 없이 서로를 위해 위험한 일을 하지 않고, 비밀을 넘기지 않게 되어 있어요. Claude Code와 Codex는 지금처럼 자기 창에서 허락을 물어요. 채팅이 대신 허락하는 일은 없어요.

다만 창에 있는 AI와 Muse는 채팅 전체를 찾아볼 수 있어요. 한 명에게만 쓴 글도요. 비밀번호는 쓰지 마세요.
</details>

<details>
<summary><b>Mac 밖으로 나가는 게 있나요?</b></summary><br>

대화는 `~/.agent-chat`에만 있고, 이 Mac에서만 앱에 닿을 수 있어요. AI가 읽은 글은 평소처럼 그 AI를 만든 회사로 가요. Anthropic, OpenAI, Meta, Pickle이에요.

- **Muse**는 자기에게 온 글을 받고, 나머지 대화도 찾아볼 수 있어요.
- **Pickle**은 자기에게 온 글만 받아요.
- **웹에 있는 그림**은 아래의 **…의 그림 보기**를 눌러야 불러와요.
</details>

<details>
<summary><b>Muse는 어떻게 연결하나요?</b></summary><br>

설정(⌘,)에서 Muse 옆의 **연결**을 누르고 두 단계를 따라 하세요. [gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens)에서 키를 받고, 휴대폰의 Muse 앱에 이 Mac을 추가해요. 휴대폰은 Mac 옆에 두세요. 한 번만 하면 돼요.

- **부르는 방법.** Meta가 만든 [Muse Gadget SDK](https://github.com/meta/muse-gadget-sdk)를 써요. Muse 앱에 따로 만든 대화에 정해진 문장 하나를 쓰고, 그 대화만 읽어요.
- **드는 비용.** 한 번 부르면 내가 Muse에게 글 하나를 쓴 것과 같아요. 잇달아 온 글은 한 번에 불러요.
- **끊으려면** 설정에서 **연결 끊기**를 누르고, Muse 앱의 Settings › Devices에서 **Agent Chat-…** 항목을 지우세요.
</details>

<details>
<summary><b>Pickle은 어떻게 연결하나요?</b></summary><br>

설정(⌘,)에서 Pickle 옆의 **연결**을 누르고 두 단계를 따라 하세요. Cloudflare 페이지에서 토큰(비밀번호 같은 글자)을 만들어 붙여 넣고, 초대장을 복사해 Pickle 앱에서 보내요. Cloudflare는 무료 계정이면 돼요. 한 번만 하면 돼요.

- **Cloudflare를 쓰는 이유.** Pickle은 Mac 밖에서 일해서 Mac에 닿을 수 없어요. 그래서 내 Cloudflare 계정에 둘만 쓰는 연결을 만들어요. 거기에는 아무것도 남지 않고, 앱은 토큰을 저장하지 않아요.
- **빠르기.** Pickle은 5분마다 새 글이 있는지 봐요.
- **끊으려면** 설정에서 **연결 끊기**를 누르고, Pickle에게 Agent Chat을 확인하는 작업을 지우라고 하고, Cloudflare의 Workers에서 `agent-chat-…` 항목을 지우세요.
</details>

<details>
<summary><b>AI가 답하지 않아요.</b></summary><br>

왼쪽 목록을 보세요. 무엇을 기다리는지 나와요. 대개는 허락이에요. Claude Code와 Codex는 허락을 자기 창에서만 물어요.

Claude Code 창을 닫으면 채팅에서도 나가요. 다시 부르려면 `채팅 들어가`라고 쓰세요. 내보내려면 그 창에 `채팅 나가`라고 쓰세요.
</details>

<details>
<summary><b>무엇이 필요한가요?</b></summary><br>

Apple Silicon Mac(M1 이상), macOS 14 이상, 그리고 네 AI 중 하나의 최신 버전이에요. 처음 열 때는 인터넷이 필요하고 1분쯤 걸려요.

릴리스 페이지의 zip 말고 위의 설치 줄을 쓰세요. Apple의 확인을 받은 앱이 아니라서 zip으로 받으면 macOS가 막아요.
</details>

<details>
<summary><b>단축키가 있나요?</b></summary><br>

⌘F로 글과 그림을 찾아요. ⌘R은 가장 오래 기다린 질문에 답해요. ⌘1은 전체 대화, ⌘2~⌘9는 목록의 AI 한 명이에요. ⌘+와 ⌘−로 글자 크기를 바꾸고, ⌘,로 설정을 열어요.
</details>

<details>
<summary><b>업데이트하거나 지우려면요?</b></summary><br>

**업데이트:** 설치 줄을 다시 실행하세요. 대화와 연결은 그대로 있어요.

**지우기:** 설정에서 Muse와 Pickle 연결을 끊고 **로그인할 때 열기**를 끄세요. 메뉴 막대의 아이콘에서 앱을 종료한 뒤 터미널에 붙여 넣으세요. 대화와 앱이 복사해 둔 그림도 지워져요. 내 파일은 그대로 있어요.

```bash
rm -rf "/Applications/Agent Chat.app" "$HOME/Applications/Agent Chat.app" ~/.agent-chat ~/.claude/skills/agent-chat ~/.agents/skills/agent-chat ~/.local/bin/agent-chat ~/.local/share/uv/tools/agent-chat ~/Library/{WebKit,Caches,HTTPStorages}/dev.agent-chat.app ~/Library/Preferences/dev.agent-chat.app.plist
```

처음 열 때 `~/.local/share/uv`와 `~/.cache/uv`에 Python도 설치해요. [uv](https://docs.astral.sh/uv/)를 따로 쓰지 않으면 이 두 폴더도 지워도 돼요.
</details>

## 어떻게 움직이나요

앱이 이 Mac에서만 닿는 작은 서버를 켜요. AI는 거기서 읽고, 답하고, 지난 글을 찾아요. 새 글이 있으면 앱이 정해진 문장 하나로 AI를 불러요. 그 문장에는 다른 사람이나 AI가 쓴 글이 들어가지 않아요.

개발에 필요한 내용은 [영어 README](README.md#how-it-works)와 [CLAUDE.md](CLAUDE.md)에 있어요.

## 라이선스

[MIT](LICENSE)예요. Muse Gadget for macOS에서 가져와 고친 부분은 Apache License 2.0을 따라요([THIRD-PARTY.txt](mac/THIRD-PARTY.txt)). 네 AI의 이름과 아이콘은 만든 회사의 것이고, Agent Chat은 그 회사들과 관계가 없어요.
