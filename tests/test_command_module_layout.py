import ast
import unittest
from pathlib import Path


EXPECTED_COMMAND_MODULES = {
    "voice", "vacation", "verification", "scrim", "ticket", "settings",
    "moderation", "games", "utilities", "loadout", "ledger", "system",
    "probation", "tax",
}


class CommandModuleLayoutTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(__file__).resolve().parents[1]
        self.commands_dir = self.repo / "commands"

    def test_all_command_categories_exist(self):
        actual = {
            path.stem for path in self.commands_dir.glob("*.py")
            if path.stem != "__init__" and path.stem != "_context"
        }
        self.assertEqual(actual, EXPECTED_COMMAND_MODULES)

    def test_commands_are_registered_once_in_category_modules(self):
        names = []
        for path in self.commands_dir.glob("*.py"):
            if path.stem.startswith("_") or path.stem == "__init__":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if any(
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "command"
                    for dec in node.decorator_list
                ):
                    names.append(node.name)

        self.assertEqual(len(names), 49)  # 쨈미나이봇: /통화방입장·/구독정보 제외 (+/환영인증안내·/통화예외등록·/포션지급)
        self.assertEqual(len(names), len(set(names)))

    def test_core_does_not_register_slash_commands_directly(self):
        core = ast.parse((self.repo / "momo_app.py").read_text(encoding="utf-8"))
        names = []
        for node in ast.walk(core):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "command"
                    for dec in node.decorator_list
                ):
                    names.append(node.name)
        self.assertEqual(names, [])


class CoreStaysSmallTests(unittest.TestCase):
    """카테고리 기능(버튼·모달·View)은 momo_app.py가 아니라 카테고리 파일에 둡니다."""

    def test_core_has_no_ui_classes(self):
        repo = Path(__file__).resolve().parents[1]
        core = ast.parse((repo / "momo_app.py").read_text(encoding="utf-8"))
        classes = [node.name for node in core.body if isinstance(node, ast.ClassDef)]
        self.assertEqual(classes, [])

    def test_shared_feature_modules_exist(self):
        repo = Path(__file__).resolve().parents[1]
        for name in ("database", "server_logs", "miniapp", "voice_password_panel"):
            self.assertTrue((repo / "features" / f"{name}.py").exists(), name)


if __name__ == "__main__":
    unittest.main()
