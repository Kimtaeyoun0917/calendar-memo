"""창 위치 계산: 마우스 위치 표시, 화면 밖 보정, 모니터 가장자리 스냅.

UI 위젯에 의존하지 않는 순수 계산이라 헤드리스로 단위 테스트할 수 있다.
좌표는 모두 Qt의 QRect/QPoint/QSize(전역 좌표)를 쓴다.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QSize

# 창을 모니터 벽 가까이 가져가면 붙는 거리(px)
SNAP_THRESHOLD = 16
# 마우스 위치에 띄울 때 커서가 창 안쪽에 들어오는 여백(px)
CURSOR_INSET = 12


def screen_for_point(point: QPoint, screens: list[QRect]) -> QRect | None:
    """점을 포함하는 화면(작업 영역)을 찾는다. 없으면 가장 가까운 화면."""
    if not screens:
        return None
    for rect in screens:
        if rect.contains(point):
            return rect
    def distance2(rect: QRect) -> int:
        cx = min(max(point.x(), rect.left()), rect.right())
        cy = min(max(point.y(), rect.top()), rect.bottom())
        return (point.x() - cx) ** 2 + (point.y() - cy) ** 2
    return min(screens, key=distance2)


def screen_for_rect(rect: QRect, screens: list[QRect]) -> QRect | None:
    """창과 가장 많이 겹치는 화면. 겹치는 게 없으면 중심이 가까운 화면."""
    if not screens:
        return None
    best = None
    best_area = 0
    for screen in screens:
        inter = screen.intersected(rect)
        area = inter.width() * inter.height() \
            if not inter.isEmpty() else 0
        if area > best_area:
            best, best_area = screen, area
    if best is not None:
        return best
    return screen_for_point(rect.center(), screens)


def clamp_rect_to_screen(rect: QRect, screen: QRect) -> QRect:
    """창이 화면(작업 영역) 밖으로 나가지 않게 위치만 보정한다.

    창이 화면보다 크면 왼쪽·위쪽을 화면 모서리에 맞춘다.
    """
    x = rect.x()
    y = rect.y()
    if rect.width() >= screen.width():
        x = screen.left()
    else:
        x = min(max(x, screen.left()), screen.right() - rect.width() + 1)
    if rect.height() >= screen.height():
        y = screen.top()
    else:
        y = min(max(y, screen.top()),
                screen.bottom() - rect.height() + 1)
    return QRect(x, y, rect.width(), rect.height())


def position_at_cursor(cursor: QPoint, size: QSize,
                       screens: list[QRect],
                       inset: int = CURSOR_INSET) -> QPoint:
    """마우스 커서 위치에 창을 띄울 좌표.

    커서가 창 왼쪽 위 안쪽에 오도록 놓고, 화면 밖으로 나가면
    커서가 있는 모니터 안으로 밀어 넣는다.
    """
    rect = QRect(cursor.x() - inset, cursor.y() - inset,
                 size.width(), size.height())
    screen = screen_for_point(cursor, screens)
    if screen is None:
        return rect.topLeft()
    return clamp_rect_to_screen(rect, screen).topLeft()


def snap_rect(rect: QRect, screens: list[QRect],
              threshold: int = SNAP_THRESHOLD) -> QRect:
    """창 가장자리가 모니터 벽에 가까우면 벽에 붙인 위치를 반환한다.

    왼쪽·오른쪽·위·아래 각각 독립적으로 판정한다. 창이 화면보다
    크면 그 방향은 붙이지 않는다.
    """
    screen = screen_for_rect(rect, screens)
    if screen is None or threshold <= 0:
        return QRect(rect)
    x, y = rect.x(), rect.y()
    if rect.width() < screen.width():
        if abs(rect.left() - screen.left()) <= threshold:
            x = screen.left()
        elif abs(rect.right() - screen.right()) <= threshold:
            x = screen.right() - rect.width() + 1
    if rect.height() < screen.height():
        if abs(rect.top() - screen.top()) <= threshold:
            y = screen.top()
        elif abs(rect.bottom() - screen.bottom()) <= threshold:
            y = screen.bottom() - rect.height() + 1
    return QRect(x, y, rect.width(), rect.height())


def is_rect_visible(rect: QRect, screens: list[QRect],
                    min_visible: int = 80) -> bool:
    """저장된 창 위치가 지금 모니터 구성에서 보이는지 판정한다.

    모니터를 뺐거나 해상도가 바뀌어 창이 화면 밖에 있으면 False라서
    호출 쪽이 기본 위치로 되돌릴 수 있다.
    """
    if rect.isEmpty() or not screens:
        return False
    for screen in screens:
        inter = screen.intersected(rect)
        if inter.isEmpty():
            continue
        if inter.width() >= min(min_visible, rect.width()) \
                and inter.height() >= 40:
            return True
    return False


def available_screen_rects() -> list[QRect]:
    """모든 모니터의 작업 영역(작업표시줄 제외) 목록."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return []
    return [screen.availableGeometry() for screen in app.screens()]
