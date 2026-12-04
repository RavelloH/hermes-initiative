import unittest,sqlite3,json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from hermes_initiative.runtime import tick

class RuntimeLockTests(unittest.TestCase):
    def test_disabled_does_not_create_files(self):
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            (home/"config.yaml").write_text("{}",encoding="utf8")
            self.assertEqual(tick(home,"fixture")["status"],"disabled")
            self.assertFalse((home/"plugin-data").exists())
    def test_competing_dispatcher(self):
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            root=home/"plugin-data"/"fixture"
            root.mkdir(parents=True)
            with closing(sqlite3.connect(root/"runtime-lock.db",isolation_level=None)) as db:
                db.execute("BEGIN IMMEDIATE")
                with patch("hermes_initiative.runtime._tick") as mock:
                    self.assertEqual(tick(home,"fixture")["status"],"dispatcher_unavailable")
                    mock.assert_not_called()
                db.rollback()
            with patch("hermes_initiative.runtime._tick",return_value={"status":"ok"}) as mock:
                self.assertEqual(tick(home,"fixture")["status"],"ok")
                mock.assert_called_once()

    def test_removed_checker_is_fenced(self):
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            root=home/'plugin-data'/'fixture'
            root.mkdir(parents=True)
            with patch('hermes_initiative.runtime._tick') as mock:
                self.assertEqual(tick(home,'fixture',require_installed=True)['status'],'not_installed')
                mock.assert_not_called()
            (root/'inference-enabled').touch()
            with patch('hermes_initiative.runtime._tick',return_value={'status':'ok'}) as mock:
                self.assertEqual(tick(home,'fixture',require_installed=True)['status'],'ok')
                mock.assert_called_once()
