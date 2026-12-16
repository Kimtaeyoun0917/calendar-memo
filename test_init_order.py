"""MainWindow.__init__ 초기화 순서 정적 검사 (PyQt6 불필요).

실행: python test_init_order.py

배경: _build_title_row()가 self.calendar 생성 전에 호출되면서
today_btn.clicked.connect(self.calendar.go_today) 가 즉시 평가돼
AttributeError로 앱이 죽은 적이 있다. UI 실행 테스트가 어려운
환경에서도 같은 패턴을 잡기 위해, __init__에서 호출되는 메서드를
호출 순서대로 펼쳐 가며 "아직 대입되지 않은 self.* 속성 참조"를
찾는다. 람다 안의 참조는 나중에 실행되므로 제외하고,
hasattr/getattr 가드는 안전한 것으로 본다.
"""

import ast
from pathlib import Path

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def _is_self(node):
    return isinstance(node, ast.Name) and node.id == "self"


def _hasattr_guards(node):
    """hasattr(self, "x") 형태에서 보호되는 속성 이름 집합."""
    guards = set()
    for sub in ast.walk(node):
        if (isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == "hasattr"
                and len(sub.args) == 2 and _is_self(sub.args[0])
                and isinstance(sub.args[1], ast.Constant)
                and isinstance(sub.args[1].value, str)):
            guards.add(sub.args[1].value)
    return guards


class _InitOrderChecker:
    def __init__(self, class_node):
        self.methods = {
            node.name: node for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        # 클래스 수준 속성(시그널 등)은 처음부터 존재한다.
        self.assigned = set()
        for node in class_node.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.assigned.add(target.id)
            elif isinstance(node, ast.AnnAssign) and \
                    isinstance(node.target, ast.Name):
                self.assigned.add(node.target.id)
        self.problems = []
        self._expanding = []

    def run(self):
        init = self.methods.get("__init__")
        assert init is not None, "__init__ 없음"
        self._expanding.append("__init__")
        self._process_body(init.body, "__init__")
        return self.problems

    # -- 순회 ---------------------------------------------------------

    def _process_body(self, stmts, context):
        for stmt in stmts:
            self._process(stmt, context, frozenset())

    def _process(self, node, context, guarded):
        if isinstance(node, (ast.Lambda, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            return  # 나중에 실행되는 코드는 제외
        if isinstance(node, ast.IfExp):
            self._process(node.test, context, guarded)
            self._process(node.body, context,
                          guarded | _hasattr_guards(node.test))
            self._process(node.orelse, context, guarded)
            return
        if isinstance(node, ast.If):
            self._process(node.test, context, guarded)
            body_guarded = guarded | _hasattr_guards(node.test)
            for stmt in node.body:
                self._process(stmt, context, body_guarded)
            for stmt in node.orelse:
                self._process(stmt, context, guarded)
            return
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            if node.value is not None:
                self._process(node.value, context, guarded)
            targets = node.targets if isinstance(node, ast.Assign) \
                else [node.target]
            for target in targets:
                self._process_target(target, context, guarded)
            return
        if isinstance(node, ast.AugAssign):
            self._process_target(node.target, context, guarded,
                                 load=True)
            self._process(node.value, context, guarded)
            return
        if isinstance(node, ast.Call):
            self._process_call(node, context, guarded)
            return
        if isinstance(node, ast.Attribute) and _is_self(node.value) \
                and isinstance(node.ctx, ast.Load):
            attr = node.attr
            if attr not in self.assigned and attr not in self.methods \
                    and attr not in guarded:
                self.problems.append(
                    f"{context} (줄 {node.lineno}): "
                    f"self.{attr} 참조 시점에 아직 대입 전")
            return
        for child in ast.iter_child_nodes(node):
            self._process(child, context, guarded)

    def _process_target(self, target, context, guarded, load=False):
        if isinstance(target, ast.Attribute) and _is_self(target.value):
            if load and target.attr not in self.assigned \
                    and target.attr not in guarded:
                self.problems.append(
                    f"{context} (줄 {target.lineno}): "
                    f"self.{target.attr} 참조 시점에 아직 대입 전")
            self.assigned.add(target.attr)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                self._process_target(elt, context, guarded, load)
        else:
            # self.x[k] = ... 같은 경우 self.x 참조를 검사한다.
            self._process(target, context, guarded)

    def _process_call(self, node, context, guarded):
        func = node.func
        # hasattr(self, "x") / getattr(self, "x", ...) 는 가드라 안전.
        if isinstance(func, ast.Name) and func.id in ("hasattr",
                                                      "getattr") \
                and node.args and _is_self(node.args[0]):
            for arg in node.args[1:]:
                self._process(arg, context, guarded)
            for kw in node.keywords:
                self._process(kw.value, context, guarded)
            return
        # self.method(...) 직접 호출은 메서드 호출로 본다(상속 메서드 포함).
        # 이 클래스에 정의된 메서드면 본문을 그 자리에서 펼친다.
        # self.calendar.go_today()처럼 중간 속성이 있으면 그 속성은 검사한다.
        method_name = None
        if isinstance(func, ast.Attribute) and _is_self(func.value):
            if func.attr in self.methods:
                method_name = func.attr
        else:
            self._process(func, context, guarded)
        for arg in node.args:
            self._process(arg, context, guarded)
        for kw in node.keywords:
            self._process(kw.value, context, guarded)
        if method_name and method_name not in self._expanding:
            self._expanding.append(method_name)
            self._process_body(self.methods[method_name].body,
                               method_name)
            self._expanding.pop()


def find_init_order_problems(source, class_name="MainWindow"):
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return _InitOrderChecker(node).run()
    raise AssertionError(f"클래스 {class_name} 없음")


def test_main_window_init_order():
    print("[MainWindow 초기화 순서]")
    source = (Path(__file__).parent / "main.py").read_text(
        encoding="utf-8")
    problems = find_init_order_problems(source)
    for problem in problems:
        print(f"  문제: {problem}")
    check("대입 전 self.* 참조 없음", problems == [])


def test_checker_catches_original_bug():
    print("[검사기가 원래 버그를 잡는지]")
    buggy = '''
class MainWindow:
    def __init__(self):
        self._build_title_row()
        self.calendar = object()

    def _build_title_row(self):
        connect(self.calendar.go_today)
'''
    problems = find_init_order_problems(buggy)
    check("calendar 대입 전 참조를 잡음",
          len(problems) == 1 and "calendar" in problems[0])

    fixed = '''
class MainWindow:
    def __init__(self):
        self.calendar = object()
        self._build_title_row()

    def _build_title_row(self):
        connect(self.calendar.go_today)
        connect(lambda: self.later.go_today)
'''
    check("고친 순서와 람다 참조는 통과",
          find_init_order_problems(fixed) == [])


if __name__ == "__main__":
    test_main_window_init_order()
    test_checker_catches_original_bug()
    print(f"\n전부 통과 ({PASS}개 검사)")
