import ast
import unittest
from pathlib import Path


class SettingsDashboardSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Path(__file__).resolve().parents[1]
        cls.source_path = cls.repo / "commands" / "settings.py"
        cls.source = cls.source_path.read_text(encoding="utf-8")
        cls.core_source = (cls.repo / "momo_app.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)

    def test_settings_is_one_top_level_slash_command(self):
        settings_commands = []
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                call = decorator if isinstance(decorator, ast.Call) else None
                if not call or not isinstance(call.func, ast.Attribute):
                    continue
                if call.func.attr != "command":
                    continue
                for keyword in call.keywords:
                    if keyword.arg == "name" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "설정":
                        settings_commands.append(node.name)
        self.assertEqual(settings_commands, ["settings_dashboard"])
        self.assertNotIn("settings_group = app_commands.Group", self.source + self.core_source)

    def test_dashboard_views_are_present(self):
        for class_name in (
            "SettingsHomeView",
            "ChannelSettingsMenuView",
            "ChannelSettingsView",
            "RoleSettingsView",
            "CommandChannelSettingsView",
        ):
            self.assertIn(f"class {class_name}", self.source)


if __name__ == "__main__":
    unittest.main()
