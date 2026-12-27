"""Generated boot configuration and GUI wiring; no real boot or block writes."""
import sys
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from ui import App

class BootConfigTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.grub=self.root/'boot/grub/grub.cfg'; self.grub.parent.mkdir(parents=True)
        self.iso=self.root/'isolinux/isolinux.cfg'; self.iso.parent.mkdir()
        self.live=self.iso.with_name('live.cfg')
        self.grub.write_text('source /boot/grub/config.cfg\nmenuentry "Live" {\n}\nmenuentry "Fallback" {\n}\n')
        self.iso.write_text('prompt 1\ninclude live.cfg\n')
        self.live.write_text('label live-amd64\n  kernel /live/vmlinuz\nlabel fallback\n')

    def run_hook(self):
        return subprocess.run(['sh',str(ROOT/'scripts/live-boot-autostart.sh')],cwd=self.root,capture_output=True,text=True)

    def test_autostart_keeps_live_and_fallback(self):
        live_before=self.live.read_bytes()
        result=self.run_hook(); self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('set timeout=1',self.grub.read_text())
        self.assertIn('menuentry "Fallback"',self.grub.read_text())
        self.assertIn('default live-amd64',self.iso.read_text())
        self.assertIn('include live.cfg',self.iso.read_text())
        self.assertEqual(live_before,self.live.read_bytes())

    def test_idempotent(self):
        self.assertEqual(self.run_hook().returncode,0)
        before=(self.grub.read_bytes(), self.iso.read_bytes())
        self.assertEqual(self.run_hook().returncode,0)
        self.assertEqual(before,(self.grub.read_bytes(),self.iso.read_bytes()))

    def test_missing_label_leaves_both_menus_unchanged(self):
        self.live.write_text('no label\n'); before=(self.grub.read_bytes(),self.iso.read_bytes())
        self.assertNotEqual(self.run_hook().returncode,0)
        self.assertEqual(before,(self.grub.read_bytes(),self.iso.read_bytes()))

    def test_ambiguous_grub_anchor_refused(self):
        self.grub.write_text('source /boot/grub/config.cfg\nsource /boot/grub/config.cfg\n')
        before=(self.grub.read_bytes(), self.iso.read_bytes())
        self.assertNotEqual(self.run_hook().returncode,0)
        self.assertEqual(before,(self.grub.read_bytes(),self.iso.read_bytes()))

    def test_launcher_wiring_retains_live_mount_guard(self):
        launcher=(ROOT/'scripts/live-launch.sh').read_text()
        build=(ROOT/'scripts/build-inside.sh').read_text()
        self.assertIn('mountpoint -q /run/vanwa-data',launcher)
        self.assertIn('exec python3 /opt/vanwa/ui.py --inventory --output /run/vanwa-data/certificat --live-shutdown',launcher)
        self.assertIn('autologin-user=vanwa',build)
        self.assertIn('user-session=vanwa',build)
        self.assertIn('Before=display-manager.service',build)
        self.assertIn('Exec=/usr/local/bin/vanwa-live-launch',build)
        self.assertIn('0200-vanwa-plymouth.hook.chroot',build)

    def test_live_gui_fullscreen_call_is_gated(self):
        for live in (True,False):
            with self.subTest(live=live), patch('ui.live_environment',return_value=live), patch('ui.diag.install_tk_hook'), patch('ui.disable_screen_sleep',return_value=[]), patch('ui.Image.open'), patch('ui.ImageTk.PhotoImage'), patch('ui.tk.Frame'), patch('ui.tk.Label'), patch('ui.ttk.Style'), patch('ui.ttk.Progressbar'), patch.object(App,'refresh_battery'), patch.object(App,'home'):
                root=Mock(); app=App(root, False, self.root/'certificat', live_shutdown=live)
                self.assertEqual(app.physical_mode,live)
                if live: root.attributes.assert_called_once_with('-fullscreen',True)
                else: root.attributes.assert_not_called()
