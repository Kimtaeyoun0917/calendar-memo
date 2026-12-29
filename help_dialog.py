"""초보자용 도움말 창.

왼쪽 목차에서 주제를 고르거나 검색어로 찾을 수 있다.
라이트/다크 테마와 폰트 크기 설정을 따른다.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
)

from theme import current as current_theme, scaled

# (제목, 본문 HTML) — 본문은 테마 색상을 입혀 표시한다.
HELP_SECTIONS: list[tuple[str, str]] = [
    ("👋 처음 시작하기", """
<h2>처음 시작하기</h2>
<p>달력 메모는 날짜를 눌러 일정을 적고, 정해진 시각에 팝업으로
알려주는 프로그램입니다. 어렵게 생각하지 마세요. 딱 세 가지만
알면 됩니다.</p>
<ol>
<li><b>일정 추가</b>: 날짜를 <b>더블클릭</b>하거나, 아래 파란
<b>＋ 버튼</b>을 누르거나, 상단 입력창에
<b>"금요일 오후 3시 병원"</b>처럼 적고 Enter를 누르세요.</li>
<li><b>일정 보기</b>: 달력 안 일정을 <b>클릭</b>하면 상세 내용이
팝업으로 뜹니다. 날짜를 클릭하면 아래에 그날 일정 카드가 보입니다.</li>
<li><b>일정 고치기</b>: 일정을 <b>우클릭</b>하면 바로 수정 창이
열립니다. (설정에서 우클릭 메뉴로 바꿀 수도 있습니다.)</li>
</ol>
<h3>화면 구성</h3>
<ul>
<li><b>상단 한 줄</b>: 연월 제목 · 자연어 등록 입력 · 월간/주간/일간
전환 · 이전/다음/오늘 · 검색(🔍) · 설정(⚙) · 도움말(❓)</li>
<li><b>달력</b>: 날짜 칸 안에 일정이 색상 라벨로 표시됩니다.
숫자 배지는 그날 일정 개수, 빨간 글자는 공휴일입니다.</li>
<li><b>아래 일정 영역</b>: 선택한 날짜의 일정 카드 목록.
가운데 구분선을 드래그해 높이를 조절하고, "▼ 일정 접기" 버튼으로
접어 달력만 크게 볼 수 있습니다.</li>
<li><b>하단 바</b>: 달력/검색/휴지통/미니 달력/설정/도움말 버튼과
파란 ＋ 추가 버튼.</li>
</ul>
<p>창을 닫아도 프로그램은 화면 오른쪽 아래 <b>시스템 트레이</b>에
남아 알람을 계속 울립니다. 완전히 끄려면 트레이 아이콘을 우클릭해
"종료"를 누르세요.</p>
"""),
    ("📅 일정 등록·수정·삭제", """
<h2>일정 등록·수정·삭제</h2>
<h3>등록하는 방법 4가지</h3>
<ol>
<li>날짜 칸 <b>더블클릭</b></li>
<li>하단 파란 <b>＋ 버튼</b> (선택한 날짜로 등록)</li>
<li>상단 <b>자연어 입력창</b>에 문장 입력 후 Enter</li>
<li>단축키 <b>Ctrl+N</b></li>
</ol>
<p>등록 창은 <b>메모 → 분류 → 시간(날짜·종일 포함) → 색상 →
반복·알람 → 첨부파일</b> 순서이고, 창을 열면 바로 메모에 입력할 수
있습니다.
별도의 제목 입력칸은 없으며, <b>메모 첫 줄(앞부분)</b>이 달력에
제목으로 표시됩니다. <b>분류</b>는 체크박스로 하나만 고르고
(다시 누르면 해제), 분류를 고르면 그 분류의 색이 일정 색으로
자동으로 바뀝니다. 필요하면 색상 칸에서 일정별로 따로 바꿀 수
있습니다. 분류 옆 <b>분류 편집</b> 버튼(또는 설정 → 분류·색상)에서
분류 이름과 색을 추가·수정·삭제할 수 있습니다. 기본 분류는
업무·회의·의회일정·개인·기념일·기타이며, 서로 다른 기본색이
지정되어 있습니다. 시간 칸을 클릭하면 전체가 선택되어 바로
덮어쓸 수 있고, <b>09:30</b>, <b>1430</b>, <b>오후 2:30</b>처럼
직접 타이핑하거나 시간 칸 옆 🕐 버튼을 누르면 시·분을 버튼으로
빠르게 고를 수 있습니다. 시간 옆에서 24시간제(기본)/12시간제를
고를 수 있으며 선택은 저장되어 유지되고, 달력·일정 카드·상세·
공유에도 같은 형식으로 표시됩니다. 새 일정 시간은
현재 시간 +10분이 기본입니다. 시작 시간을 정하거나 바꾸면
끝나는 시간도 시작 시간과 같게 자동으로 맞춰지며, 필요하면
끝나는 시간만 따로 바꿀 수 있습니다.</p>
<h3>수정·삭제</h3>
<ul>
<li>일정 <b>우클릭</b> → 바로 수정 창이 열립니다.</li>
<li>일정 <b>클릭</b> → 상세 팝업에서 수정/복제/공유/삭제 버튼.</li>
<li>일정 <b>더블클릭</b> → 수정 창.</li>
<li>삭제한 일정은 <b>휴지통</b>으로 갑니다. 영원히 보관되며
복원할 수 있고, 비우기는 직접 누를 때만 일어납니다.</li>
<li><b>반복 일정 삭제</b>: 반복 일정을 지우면 범위를 물어봅니다.
<b>이 일정만 삭제</b>(그 회차만 건너뛰기) / <b>이 일정 이후 모두
삭제</b>(선택한 회차부터 그 이후 반복 끝내기) / <b>관련된 일정 모두
삭제</b>(반복 전체를 휴지통으로) 중에서 고릅니다.</li>
</ul>
<h3>날짜 옮기기</h3>
<p>달력에서 일정을 <b>드래그</b>해 다른 날짜 칸에 놓으면 시간이
유지된 채 날짜가 바뀝니다. 반복 일정은 전체를 옮길지, 그 회차만
복제해 옮길지 물어봅니다. 일간 보기에서는 시간 행에 놓으면
시작 시간도 바뀝니다.</p>
<h3>메모 첫 줄 자동 인식</h3>
<ul>
<li>메모 첫 줄(달력에 제목으로 보이는 줄)에 <b>"09시 30분"</b> 같은
시간이 있으면 일정 시간과 알람이 자동으로 맞춰집니다.</li>
<li>메모 첫 줄에 <b>회의·미팅·면담</b> 같은 단어가 있으면 정시·10분 전·
30분 전·1시간 전 알람이 자동으로 켜집니다.</li>
<li>같은 시간에 다른 일정도 추가할 수 있고, 겹치는 일정이 있으면 저장할 때 <b>한 번 알림</b>이
뜹니다.</li>
</ul>
<p>이 자동 기능은 설정 → 스마트 기능에서 각각 끌 수 있습니다.</p>
"""),
    ("🗣 자연어로 등록하기", """
<h2>자연어로 등록하기</h2>
<p>상단 입력창에 평소 말하듯 적고 Enter를 누르면 날짜·시간·내용을
자동으로 알아듣고 등록 창을 엽니다. 확인 후 저장만 누르면 됩니다.</p>
<table>
<tr><th>이렇게 입력하면</th><th>이렇게 등록됩니다</th></tr>
<tr><td>금요일 오후 3시 병원</td><td>이번 주 금요일 15:00, 메모 "병원"</td></tr>
<tr><td>내일 9시 30분 회의</td><td>내일 09:30, 메모 "회의" (알람 자동)</td></tr>
<tr><td>다음주 월요일 오전 10시부터 11시까지 보고</td>
<td>다음 주 월요일 10:00~11:00, 메모 "보고"</td></tr>
<tr><td>모레 점심 약속</td><td>모레, 현재 시각, 메모 "점심 약속"</td></tr>
<tr><td>12월 25일 크리스마스</td><td>12월 25일, 현재 시각</td></tr>
</table>
<ul>
<li>인식한 날짜·시간 표현은 <b>메모에서 빠집니다</b>.
메모 첫 줄이 달력의 제목으로 표시됩니다.</li>
<li>시간을 말하지 않으면 <b>현재 시각</b>으로 넣습니다.
날짜만 말했으면 그 날짜의 현재 시각입니다.</li>
<li>이해하지 못하면 예시를 보여주며 알려줍니다. 그럴 땐 날짜를
더블클릭해 직접 등록하세요.</li>
</ul>
"""),
    ("🔁 반복과 알람", """
<h2>반복과 알람</h2>
<p>일정 추가/수정 창의 <b>"🔁 반복 · ⏰ 알람"</b> 영역에서
반복 주기와 알람 시점을 한눈에 보고 고를 수 있습니다.
맨 위 요약 문장이 지금 설정을 한 줄로 보여줍니다.</p>
<p><b>예:</b> "🔁 매주 월요일 반복 · ⏰ 시작 10분 전 알람"</p>
<h3>반복</h3>
<ul>
<li><b>반복 없음 / 반복</b> 체크란에서 먼저 고릅니다. 기본은
반복 없음이며, 새 일정에서 고른 선택과 반복 설정은 저장되어
다음 새 일정에서도 유지됩니다.</li>
<li>반복을 켜면 매일 / 평일만 / 매주 / 격주 / 매월 / 매년 /
사용자 지정 중에서 고릅니다.</li>
<li>사용자 지정에서는 간격(예: 3일마다), 요일 복수 선택,
매월 날짜 기준·몇째 주 요일 기준, 종료 조건(계속/날짜까지/
횟수까지)을 정할 수 있습니다.</li>
</ul>
<h3>알람</h3>
<ul>
<li>새 일정은 알람이 <b>기본으로 켜져</b> 있고, 시점은
<b>시작 정시</b>가 기본입니다.</li>
<li><b>일정 시작 기준</b>: 정시 / 10분 전 / 30분 전 / 1시간 전 /
1일 전을 복수 선택할 수 있습니다.</li>
<li><b>지정 시각</b>: 일정과 상관없이 정한 시각에 한 번만 /
매일 / 기간 동안 매일 울립니다. (예: 매일 아침 8시 약 먹기)</li>
<li>알람 표시 방식은 설정 → 일반에서 고릅니다.
<b>팝업창</b>은 항상 맨 위에 떠서 닫기 전까지 유지되고,
<b>오른쪽 하단 알림창</b>은 설정한 초(기본 10초)만큼 보였다
사라집니다.</li>
<li>팝업·알림창 모두 "확인" 또는 <b>5분/10분/30분 뒤 다시
알림</b>(미루기)을 누를 수 있습니다. 미루기를 누르면 창이
닫히고 지정한 시간 뒤 다시 울립니다.</li>
</ul>
<h3>기본값 바꾸기</h3>
<p>설정 → 일반 → <b>새 일정 기본값</b>에서 기본 반복, 알람
기본 켜짐/꺼짐, 기본 알람 시점(정시/10분 전/…)을 바꿀 수
있습니다. 바꾼 값은 그다음에 만드는 새 일정부터 적용됩니다.</p>
<p>알람이 안 울리면 아래 "자주 묻는 문제"를 먼저 확인하세요.</p>
"""),
    ("📎 메모·첨부·공유", """
<h2>메모·첨부·공유</h2>
<h3>메모와 링크</h3>
<ul>
<li>메모에 인터넷 주소(URL)를 적으면 자동으로 링크가 됩니다.
편집 중에는 <b>Ctrl+클릭</b>, 상세 팝업·알람에서는 그냥 클릭하면
브라우저로 열립니다.</li>
<li>입력칸에 포커스가 가면 자동으로 <b>한글 입력 모드</b>로
전환됩니다. (설정에서 끌 수 있습니다.)</li>
</ul>
<h3>첨부파일</h3>
<ul>
<li>이미지·문서 등 <b>모든 파일</b>을 첨부 영역에
<b>드래그&드롭</b>할 수 있습니다. 여러 개 동시도 됩니다.</li>
<li>화면 캡처 이미지는 <b>Ctrl+V</b>로 붙여넣으세요.</li>
<li>첨부 목록에서 더블클릭하면 파일이 열립니다.</li>
</ul>
<h3>공유</h3>
<ul>
<li><b>HTML 파일 내보내기</b>: 이미지와 첨부가 파일 안에 들어가,
프로그램이 없는 사람도 브라우저로 볼 수 있습니다.
카카오톡·메일로 보내면 됩니다. 첨부파일은 파일마다 다운로드
버튼이 있어 원래 파일명 그대로 하나씩 저장할 수 있습니다.
(MD 파일도 다운로드됩니다.)</li>
<li><b>캘린더에 반영 / 보기만 하기</b>: 공유 페이지에서 받는
사람이 고릅니다. <b>📅 캘린더에 반영</b>을 누르면 가져오기
파일(<b>.cmemo</b>)이 받아지고, 더블클릭하면 앱이 열리며 반영
확인 창이 뜹니다. 공유 HTML을 앱 창에 <b>드래그&드롭</b>하거나
<b>옵션 → 공유 파일 가져오기</b>로 열어도 됩니다. 일정·메모·
첨부·알람·반복까지 그대로 추가됩니다. <b>👀 보기만 하기</b>를
누르면 반영 버튼이 사라지고 열람만 합니다. 보기만 해서는
일정이 추가되지 않습니다. 같은 시간대 일정이 있으면 한 번
알려주고, 그래도 추가할지 선택합니다.</li>
<li><b>여러 일정 한 번에 공유 (기간·분류별)</b>: <b>옵션 → 여러
일정 한 번에 공유 (날짜 범위)</b>에서 기간(오늘 / 이번 주 /
이번 달 / 직접 기간)과 <b>분류</b>(체크한 분류만, 전체 선택·해제
포함)를 골라 한 파일로 보냅니다. 반복 일정은 이 기간에 해당하는
회차만 펼쳐서 보낼지, 반복 규칙 그대로 한 번만 실을지 고를 수
있습니다. 받는 사람은 일정 목록을 보고 전체 반영 / 일정별 개별
반영 / 보기만 하기를 고를 수 있습니다.</li>
<li><b>앱이 없는 사람</b>: 내용 열람과 첨부 다운로드에 더해,
공유 페이지의 <b>📱 휴대폰 캘린더용 ICS 받기</b>로 휴대폰
캘린더에 일정을 넣을 수 있습니다.</li>
<li><b>텍스트 요약 복사</b>: 메신저에 붙여넣기 좋은 요약을
클립보드에 복사합니다.</li>
<li>공유는 일정 창의 🔗 공유 버튼, 상세 팝업, 우클릭 메뉴
(메뉴 모드)에서 할 수 있습니다.</li>
</ul>
"""),
    ("🎨 달력 보기와 화면 꾸미기", """
<h2>달력 보기와 화면 꾸미기</h2>
<ul>
<li><b>월간/주간/일간</b>: 상단 버튼으로 전환합니다.
이전/다음(‹ ›)과 "오늘" 버튼으로 이동합니다.</li>
<li><b>전월·익월 구분</b>: 이번 달이 아닌 날짜는 음영 배경과
흐린 글자로 표시됩니다. 일정 라벨은 진한 색으로 눈에 띄게
표시됩니다.</li>
<li><b>공휴일·날씨</b>: 대한민국 공휴일(대체공휴일 포함)과
날씨 아이콘·최고/최저 기온이 날짜 칸에 표시됩니다.
날씨 도시는 설정에서 바꿀 수 있습니다.</li>
<li><b>폰트 크기</b>: 설정에서 8~20pt. 글씨뿐 아니라 달력 숫자·
카드·버튼·여백까지 전체가 비례해 커지고 작아집니다.</li>
<li><b>다크 모드</b>: 설정 → 테마에서 시스템 설정 따르기/라이트/
다크를 고릅니다. 미니 달력과 알람 팝업까지 적용됩니다.</li>
<li><b>높이 조절</b>: 달력과 아래 일정 영역 사이 구분선 가운데
그립을 드래그하세요. 비율이 저장됩니다. "▼ 일정 접기" 버튼이나
구분선 더블클릭으로 일정 영역을 접을 수도 있습니다.</li>
<li><b>일정 카드 다단</b>: 아래 일정 영역이 넓으면 카드가
2단·3단으로 자동 재배치됩니다.</li>
</ul>
"""),
    ("🪟 미니 달력과 단축키", """
<h2>미니 달력과 단축키</h2>
<h3>미니 달력</h3>
<p>항상 위에 띄울 수 있는 작은 달력입니다. 날짜를 클릭하면
그날 일정이 아래에 보이고, 날짜 더블클릭은 일정 추가,
일정 우클릭·더블클릭은 수정입니다. 단축키로 불러오면 기본적으로
<b>마우스 커서 위치</b>에 나타나고, 설정에서 <b>마지막 위치에
표시</b>로 바꿀 수 있습니다. 제목 표시줄이나 날짜 제목·아래 요약
글자 영역을 잡고 끌면 옮길 수 있고, <b>일정 추가/수정 창이 떠
있는 동안에도</b> 드래그로 치울 수 있습니다. 일정 추가/수정 창은
미니 달력보다 위에 뜨며(알람 팝업은 그보다 더 위), 편집 중
추가 버튼을 또 눌러도 창이 중복으로 열리지 않습니다.</p>
<h3>메인 창 위치</h3>
<p>창 위치와 크기가 저장되어 단축키 호출, 트레이에서 열기,
재실행 모두 같은 자리에 뜹니다. 모니터 가장자리 가까이 가져가면
<b>벽에 붙습니다</b>(멀티 모니터 지원). 설정 → 일반에서 끌 수
있습니다.</p>
<h3>단축키 목록</h3>
<table>
<tr><th>단축키</th><th>동작</th></tr>
<tr><td>Ctrl+Alt+C</td><td>달력 창 최상단으로 열기 (전역, 변경 가능)</td></tr>
<tr><td>Ctrl+Alt+M</td><td>미니 달력 켜기/끄기 (전역, 변경 가능)</td></tr>
<tr><td>Ctrl+N</td><td>일정 추가</td></tr>
<tr><td>Ctrl+F</td><td>일정 검색</td></tr>
<tr><td>F1</td><td>도움말 열기</td></tr>
<tr><td>Ctrl+V</td><td>일정 창에서 캡처 이미지 붙여넣기</td></tr>
<tr><td>Ctrl+클릭</td><td>메모 속 링크 열기</td></tr>
</table>
<p>전역 단축키는 다른 프로그램을 쓰는 중에도 동작합니다.
설정 → 일반에서 키 조합을 바꿀 수 있고, 비우면 사용하지 않습니다.
다른 프로그램과 겹치면 알려줍니다.</p>
"""),
    ("🔍 검색과 휴지통", """
<h2>검색과 휴지통</h2>
<h3>검색</h3>
<p>상단 🔍 버튼이나 <b>Ctrl+F</b>로 검색 창을 엽니다.
제목·메모에서 찾고, "휴지통 포함"을 켜면 삭제한
일정까지 찾습니다. 결과를 더블클릭하면 그 날짜로 이동합니다.</p>
<h3>휴지통</h3>
<ul>
<li>삭제한 일정은 휴지통에 <b>영원히 보관</b>됩니다.
자동으로 지워지지 않습니다.</li>
<li>하단 "휴지통" 버튼에서 복원, 영구 삭제, 비우기를 할 수
있습니다. 영구 삭제와 비우기는 되돌릴 수 없으니 확인 창이 뜹니다.</li>
</ul>
"""),
    ("💾 백업·복원·연동", """
<h2>백업·복원·연동</h2>
<p>옵션 메뉴 또는 설정 → 데이터·연동에서 할 수 있습니다.</p>
<ul>
<li><b>데이터 백업 (zip)</b>: 일정·첨부파일·설정을 zip 하나로
저장합니다. 가끔 만들어 두면 안전합니다.</li>
<li><b>백업에서 복원</b>: 백업 일시와 일정 개수를 확인한 뒤
복원합니다. 손상된 백업은 거부하고, 복원 직전 현재 데이터는
자동 백업본으로 남아 되돌릴 수 있습니다. 복원 후 프로그램이
다시 시작됩니다.</li>
<li><b>통째로 백업 (설치 exe 만들기)</b>: 프로그램까지 다 같이
묶은 설치 파일 하나를 만듭니다. 다른 컴퓨터에서 실행하면
자동 설치되면서 일정 데이터까지 복원되고 바로가기가 생깁니다.</li>
<li><b>ICS 내보내기/가져오기</b>: 휴대폰 캘린더 앱(구글 캘린더 등)과
일정을 주고받을 수 있습니다. 첨부파일과 알람은 교환되지 않습니다.</li>
<li><b>데이터 폴더 변경</b>: OneDrive·Google Drive 동기화 폴더를
지정하면 다른 PC와 데이터를 공유할 수 있습니다. 단, 여러 PC에서
동시에 켜 두면 데이터가 깨질 수 있으니 한 번에 한 PC에서만
사용하세요.</li>
</ul>
<p>서버 실시간 동기화는 지원하지 않습니다.</p>
"""),
    ("❓ 자주 묻는 문제", """
<h2>자주 묻는 문제</h2>
<h3>알람이 안 울려요</h3>
<ol>
<li>프로그램이 켜져 있는지 확인하세요. 창을 닫아도 트레이에
남아 있어야 울립니다. 트레이 아이콘이 없으면 다시 실행하세요.</li>
<li>설정에서 <b>"윈도우 시작 시 자동 실행"</b>을 켜 두면
재부팅해도 트레이로 시작해 알람이 끊기지 않습니다. (기본 꺼짐)</li>
<li>그 일정의 알람이 켜져 있는지 확인하세요. 일정 카드에 ⏰
표시가 있으면 켜진 것입니다. 우클릭 수정 창에서 확인할 수 있습니다.</li>
<li>이미 실행 중일 때 또 실행하면 기존 달력이 앞으로 나옵니다.
알람이 두 번 울리지는 않습니다.</li>
</ol>
<h3>데이터는 어디에 저장되나요?</h3>
<p>기본 위치는 <b>%APPDATA%\\CalendarMemo</b> 폴더입니다.
옵션 메뉴 → "데이터 폴더 열기"로 바로 열 수 있습니다.
exe 파일을 새 버전으로 교체해도 데이터는 그대로 유지됩니다.</p>
<h3>실행할 때 SmartScreen 경고가 떠요</h3>
<p>서명이 없는 파일이라 윈도우가 경고를 띄울 수 있습니다.
"추가 정보" → "실행"을 누르면 됩니다.</p>
<h3>프로그램이 갑자기 꺼졌어요</h3>
<p>백그라운드 작업 오류는 데이터 폴더의 <b>crash.log</b>에
기록되고 앱은 계속 동작하게 만들어져 있습니다. 문제가 반복되면
crash.log 내용을 확인하세요.</p>
<h3>한글이 아니라 영어로 입력돼요</h3>
<p>입력칸을 클릭하면 자동으로 한글 모드로 전환됩니다.
안 되면 설정 → 일반에서 "입력칸 포커스 시 한글 입력 모드로 전환"이
켜져 있는지 확인하세요.</p>
<h3>공휴일이 안 보여요</h3>
<p>공휴일은 30일마다 자동으로 업데이트됩니다. 설정에서
"공휴일 지금 업데이트"를 눌러 바로 받을 수도 있고, 네트워크가
안 되면 내장 데이터로 표시됩니다.</p>
"""),
]


class HelpDialog(QDialog):
    """목차 + 검색이 있는 도움말 창."""

    def __init__(self, parent=None, font_pt: int = 10):
        super().__init__(parent)
        self.font_pt = font_pt
        self.setWindowTitle("도움말")
        self.resize(scaled(860, font_pt), scaled(620, font_pt))
        self.setMinimumSize(scaled(560, font_pt), scaled(420, font_pt))

        layout = QVBoxLayout(self)
        title = QLabel("📖 달력 메모 도움말")
        title_font = QFont()
        title_font.setPointSize(font_pt + 6)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "궁금한 내용을 검색하세요 (예: 알람, 백업, 단축키)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search)
        layout.addWidget(self.search_edit)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.toc = QListWidget()
        for name, _body in HELP_SECTIONS:
            item = QListWidgetItem(name)
            self.toc.addItem(item)
        self.toc.currentRowChanged.connect(self._show_section)
        splitter.addWidget(self.toc)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        splitter.addWidget(self.browser)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, stretch=1)

        self.status_label = QLabel("")
        theme = current_theme()
        self.status_label.setStyleSheet(f"color:{theme.muted};")
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton("닫기")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        self.toc.setCurrentRow(0)

    # -- 내부 ---------------------------------------------------------------

    def _section_html(self, index: int) -> str:
        theme = current_theme()
        _name, body = HELP_SECTIONS[index]
        pt = self.font_pt + 1
        return f"""
        <html><head><style>
        body {{ color:{theme.text}; font-size:{pt}pt; line-height:1.55; }}
        h2 {{ color:{theme.accent}; font-size:{pt + 6}pt; }}
        h3 {{ font-size:{pt + 2}pt; margin-top:14px; }}
        table {{ border-collapse:collapse; margin:8px 0; }}
        th, td {{ border:1px solid {theme.border};
                  padding:5px 10px; text-align:left; }}
        th {{ background:{theme.surface_alt}; }}
        </style></head><body>{body}</body></html>
        """

    def _show_section(self, row: int) -> None:
        if row < 0 or row >= len(HELP_SECTIONS):
            return
        # 검색으로 숨겨진 항목이면 표시할 수 있게 되돌린다.
        item = self.toc.item(row)
        if item is not None and item.isHidden():
            item.setHidden(False)
        self.browser.setHtml(self._section_html(row))
        self.browser.verticalScrollBar().setValue(0)
        query = self.search_edit.text().strip()
        if query:
            self.browser.find(query)

    def _on_search(self, text: str) -> None:
        query = text.strip()
        if not query:
            for i in range(self.toc.count()):
                self.toc.item(i).setHidden(False)
            self.status_label.setText("")
            return
        lowered = query.lower()
        first_match = None
        match_count = 0
        for i, (name, body) in enumerate(HELP_SECTIONS):
            matched = (lowered in name.lower()
                       or lowered in body.lower())
            self.toc.item(i).setHidden(not matched)
            if matched:
                match_count += 1
                if first_match is None:
                    first_match = i
        if first_match is None:
            self.status_label.setText(
                f"'{query}'에 대한 도움말을 찾지 못했습니다.")
            self.browser.setHtml(
                self._section_html(0).replace(
                    HELP_SECTIONS[0][1],
                    f"<h2>검색 결과 없음</h2><p>'{query}'에 대한 "
                    "도움말이 없습니다. 다른 단어로 검색해 보세요.</p>"))
            return
        self.status_label.setText(
            f"'{query}' 관련 주제 {match_count}개를 찾았습니다.")
        if self.toc.currentRow() != first_match:
            self.toc.setCurrentRow(first_match)
        else:
            self._show_section(first_match)
