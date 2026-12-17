# 도빵선생 디스코드 앱 v1.1.1

메이플스토리(KMS) 디스코드 고정 정보 상황판. 하나의 메시지를 채널에 설치한 후 자동으로 수정합니다. 별도 웹 서버나 AI API가 필요하지 않습니다.

| 상황판 | 정보 | 출처 | 수집 주기 |
|---|---|---|---|
| 서버 상태 | 월드별 상태 아이콘 및 채널 응답시간 중앙값 | [MapleStatus.info](https://maplestatus.info/ko/developers) | 60초 |
| 썬데이 메이플 | 최신 혜택 원본 포스터, 일정, 상태, 원문 링크 | 넥슨 이벤트/공식 페이지 | 5분 |
| 점검 상태 | 점검 공지와 명시된 시간, 완료·취소 여부, 상대 시간 | 넥슨 공지 | 60초 |
| 업데이트 | 최근 3개 버전별 주요 수정 내역·원문 링크, 최신 표시 | 넥슨 업데이트 | 5분 |
| 이벤트 | 종료 임박(14일 이내)·진행 중·예정 이벤트, 날짜 및 원문 링크 | 넥슨 이벤트 | 5분 |

## 설치 (Debian/Linux, Python 3.10 이상)

1. [Discord Developer Portal](https://discord.com/developers/applications)에서 애플리케이션과 봇을 생성하고 이름을 `도빵선생 디스코드 앱`으로 설정하세요. Bot 토큰은 비공개로 보관합니다.
2. 설치 링크 설정에 `bot`, `applications.commands` 스코프를 포함하고 원하는 디스코드 서버에 초대합니다. 특권 인텐트는 필요 없습니다.
3. 봇에 채널 보기, 메시지 보내기, 링크 첨부(Embed Links), 메시지 기록 읽기, 메시지 고정 권한(서버/Discord 버전에 따라 메시지 관리 권한)을 부여하세요. 관리자 권한 전체를 부여할 필요는 없습니다.
4. [NEXON Open API](https://openapi.nexon.com/)에서 애플리케이션 API 키를 발급받으세요. 서버 상태판만 사용할 경우 넥슨 키는 생략할 수 있습니다.

```bash
git clone https://github.com/NokMyo/maplebot.git
cd maplebot
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
nano .env
set -a
. ./.env
set +a
python -m maplebot.bot
```

비밀 키를 README, 소스, 커밋 또는 Discord 채팅에 넣지 마세요. 프로세스를 종료하면 자동 갱신도 중지됩니다.

## 사용

서버 관리 권한을 가진 멤버만 설정 명령을 사용할 수 있습니다. 봇이 온라인이 되면 슬래시 명령어가 등록됩니다(Discord의 전파 시간이 필요할 수 있습니다).

- `/설치 종류:서버 상태 채널:#서버상태`
- `/설치 종류:썬데이 메이플 채널:#썬데이메이플`
- `/설치 종류:점검 상태 채널:#점검상태`
- `/설치 종류:업데이트 채널:#업데이트`
- `/설치 종류:이벤트 채널:#이벤트`
- `/설정`: 설치 목록
- `/새로고침`: 해당 Discord 서버의 상황판 재수집/갱신
- `/제거 종류:서버 상태`: 자동 갱신 중지 및 이전 메시지의 고정 해제

설치 명령은 정기 갱신을 기다리지 않고 즉시 최신 데이터를 조회해 상황판을 게시합니다. 설치 완료 메시지에 상황판 링크와 정보 조회 결과를 표시합니다. 조회에 실패하면 마지막 정상 데이터 또는 실패 상태를 표시하고 정기 갱신 시 재시도합니다. 동일 종류를 같은 채널에 재설치하면 기존 메시지를 수정합니다. 다른 채널로 재설치하면 기존 메시지는 갱신 중지 표시로 바뀝니다. 고정 메시지가 삭제되면 새 메시지가 생성됩니다. SQLite에 메시지 ID와 마지막 정상 응답을 저장하므로 재시작 후에도 연결이 유지됩니다. DB 파일을 삭제하지 마세요. 여러 길드가 하나의 봇을 사용할 수 있습니다.

## 24시간 실행 (systemd 예시)

아래 경로와 Unix 사용자 이름은 실제 환경에 맞게 수정하세요. `/opt/maplebot`에 레포를 설치하고 가상환경 및 .env를 생성했다는 전제입니다.

```ini
[Unit]
Description=도빵선생 디스코드 앱
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=maplebot
WorkingDirectory=/opt/maplebot
EnvironmentFile=/opt/maplebot/.env
ExecStart=/opt/maplebot/.venv/bin/python -m maplebot.bot
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

파일을 `/etc/systemd/system/maplebot.service`로 저장하고 해당 사용자에게 폴더 및 DB 쓰기 권한을 줍니다.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now maplebot
journalctl -u maplebot -f
```

## 데이터 한계 / 검증 상태

- MapleStatus는 넥슨 공식 모니터링이 아닙니다. 2026-12-18 실제 응답에서는 일부 월드의 캐시샵만 제공했고 많은 월드/채널은 누락됐습니다. 제공되지 않은 채널을 정상이라고 단정하지 않습니다. 응답 시간은 게임 내 렉이나 접속 인원을 의미하지 않습니다.
- 점검은 진행 중·예정 점검을 우선 표시합니다. 최근 공지의 제목에서 명시적인 날짜 및 시간을 파싱합니다. 복잡한 점검 제목·본문은 시간이 미확인으로 표시되므로 원문을 확인하세요. 예정 종료 시간을 지나도 실제 종료로 단정하지 않습니다.
- 썬데이: 넥슨 API 목록/상세를 이용하고 필요 시 공식 페이지의 본문 이미지 주소를 추출합니다. API에 현재 또는 예정된 썬데이가 없으면 공식 진행 및 종료 이벤트 목록을 검색합니다. 다음 공지가 없을 때에는 첫 설치라도 가장 최근 확인된 이전 공지와 포스터를 종료 상태로 표시합니다. 다음 공지가 공개되면 같은 메시지에 갱신합니다. Nexon CDN 원본 링크만 사용하며, 이미지 추출 실패 시 원문 링크를 표시합니다.
- 업데이트는 같은 버전의 여러 공지를 하나로 묶고 최근 3개 버전 중 가장 높은 버전에만 최신 표시를 붙입니다. 상세 API 또는 공식 페이지에서 명시적인 목차 링크/제목을 추출하며, 최신 버전에 최대 12개, 이전 버전에 최대 6개 항목을 보여 줍니다. 파싱할 수 없는 공지는 내용을 만들어 내지 않고 원문 링크와 미확인 표시를 제공합니다.
- 이벤트는 종료일 오름차순으로 정렬하며, 이미 종료된 이벤트와 썬데이 메이플은 제외합니다.
- 성공적으로 갱신된 정보에는 출처/갱신 간격 푸터를 표시하지 않습니다(MapleStatus 출처는 유지). 갱신 실패 시 이전 수집 시각 및 경고만 표시합니다.
- 공식 API 및 Discord 실제 로그인/게시 검증에는 운영자 키가 필요합니다. 인증 없이 확인한 서버 API 응답과 썬데이 공식 웹페이지를 제외한 API 계약은 공개 문서에 근거합니다. 데이터 형식/접근 정책 변경 시 수정이 필요할 수 있습니다.
- 갱신 실패 시 마지막 수집 시각과 실패 표시를 유지합니다. 모든 시간 표시는 KST를 기준으로 해석하고 Discord 타임스탬프는 멤버 현지 시간대에 맞게 표시됩니다.
- MapleStory와 공식 포스터의 권리는 Nexon 및 관련 권리자에게 있습니다. 이 프로젝트는 비공식입니다. 서버 데이터 제공: MapleStatus.info.

## 테스트

```bash
python -m unittest discover -s tests -v
python -m compileall -q maplebot tests
```
