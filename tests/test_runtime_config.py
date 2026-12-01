"""runtime_config 的独立回归测试（无网络、无写入副作用）。

覆盖：默认端口、HOME 发现与回退、ROOT/DATA/PORT 覆盖、端口范围校验、
中文与空格路径、board_path 选择，以及“发现过程不写文件”。
运行：python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import runtime_config as rc  # noqa: E402


def make_home(base, with_entries=True):
    """在 base 下造一个可选含 team.py/server.py 的程序目录。"""
    home = Path(base)
    home.mkdir(parents=True, exist_ok=True)
    if with_entries:
        (home / "team.py").write_text("", encoding="utf-8")
        (home / "server.py").write_text("", encoding="utf-8")
    return home


class DefaultsTest(unittest.TestCase):
    def test_default_port_is_47631(self):
        self.assertEqual(rc.discover_port({}), 47631)

    def test_default_root_is_home_parent(self):
        home = Path.cwd() / "TeamDesk" / "repo"
        self.assertEqual(rc.discover_root(home, {}), home.parent)

    def test_default_data_is_none(self):
        self.assertIsNone(rc.discover_data({}))

    def test_legacy_data_is_dot_teamdesk(self):
        self.assertEqual(rc.LEGACY_DATA, Path(".teamdesk"))


class HomeDiscoveryTest(unittest.TestCase):
    def test_home_falls_back_to_module_dir(self):
        self.assertEqual(rc.discover_home({}), Path(rc.__file__).resolve().parent)

    def test_home_rejects_invalid_env_home(self):
        with tempfile.TemporaryDirectory() as td:
            bad = make_home(Path(td) / "没有入口", with_entries=False)
            self.assertEqual(rc.discover_home({"TEAMDESK_HOME": str(bad)}),
                             Path(rc.__file__).resolve().parent)

    def test_home_rejects_partial_entries(self):
        with tempfile.TemporaryDirectory() as td:
            partial = Path(td) / "仅一个"
            partial.mkdir()
            (partial / "team.py").write_text("", encoding="utf-8")
            self.assertEqual(rc.discover_home({"TEAMDESK_HOME": str(partial)}),
                             Path(rc.__file__).resolve().parent)

    def test_home_accepts_valid_env_home(self):
        with tempfile.TemporaryDirectory() as td:
            valid = make_home(Path(td) / "程序目录")
            self.assertEqual(rc.discover_home({"TEAMDESK_HOME": str(valid)}), valid.resolve())


class OverrideTest(unittest.TestCase):
    def test_teamdesk_root_override(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "工作空间"
            root.mkdir()
            self.assertEqual(rc.discover_root(Path("C:/x"), {"TEAMDESK_ROOT": str(root)}),
                             root.resolve())

    def test_teamdesk_data_override(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "数据"
            data.mkdir()
            self.assertEqual(rc.discover_data({"TEAMDESK_DATA": str(data)}), data.resolve())

    def test_teamdesk_port_override(self):
        self.assertEqual(rc.discover_port({"TEAMDESK_PORT": "50000"}), 50000)

    def test_invalid_port_returns_none(self):
        self.assertIsNone(rc.discover_port({"TEAMDESK_PORT": "abc"}))
        self.assertIsNone(rc.discover_port({"TEAMDESK_PORT": ""}))


class ChineseAndSpaceTest(unittest.TestCase):
    def test_chinese_and_space_paths(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "团队 工作台 目录"
            valid = make_home(base)
            data = base / "运行 数据"
            data.mkdir()
            self.assertEqual(rc.discover_home({"TEAMDESK_HOME": str(valid)}), valid.resolve())
            self.assertEqual(rc.discover_root(valid, {"TEAMDESK_ROOT": str(base)}), base.resolve())
            self.assertEqual(rc.discover_data({"TEAMDESK_DATA": str(data)}), data.resolve())


class BoardPathTest(unittest.TestCase):
    def test_default_board_path_uses_legacy(self):
        project = Path("C:/Workspace/项目甲")
        self.assertEqual(rc.board_path(project), project / ".teamdesk" / "board.db")

    def test_data_override_board_path(self):
        project = Path("C:/Workspace/项目甲")
        data = Path("D:/集中数据")
        self.assertEqual(rc.board_path(project, data=data), data / "projects" / project.name / "board.db")


class ValidateTest(unittest.TestCase):
    def test_validate_accepts_actual_config(self):
        original_port = rc.PORT
        try:
            rc.PORT = 47631
            summary = rc.validate()
        finally:
            rc.PORT = original_port
        self.assertIn("HOME", summary)
        self.assertIn("PORT", summary)
        self.assertEqual(summary["PORT"], 47631)

    def test_validate_rejects_out_of_range_port(self):
        original = rc.PORT
        try:
            rc.PORT = 70000
            with self.assertRaises(ValueError):
                rc.validate()
            rc.PORT = 0
            with self.assertRaises(ValueError):
                rc.validate()
        finally:
            rc.PORT = original

    def test_validate_rejects_none_port(self):
        original = rc.PORT
        try:
            rc.PORT = None
            with self.assertRaises(ValueError):
                rc.validate()
        finally:
            rc.PORT = original


class NoWriteSideEffectTest(unittest.TestCase):
    def test_discovery_creates_no_files(self):
        with tempfile.TemporaryDirectory() as td:
            before = {p.name for p in Path(td).iterdir()}
            rc.discover_home({"TEAMDESK_HOME": str(Path(td) / "不存在")})
            rc.discover_root(Path(td), {"TEAMDESK_ROOT": str(Path(td) / "新根")})
            rc.discover_data({"TEAMDESK_DATA": str(Path(td) / "新数据")})
            rc.discover_port({"TEAMDESK_PORT": "12345"})
            after = {p.name for p in Path(td).iterdir()}
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
