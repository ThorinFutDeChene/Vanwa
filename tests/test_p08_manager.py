"""Portable launcher, safe migration, and host download destination."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import portable_update as update
import update_service as service
import export_destination as destination

def load_script(name):
    spec = importlib.util.spec_from_file_location(name.replace('-','_'), ROOT/'scripts'/name)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

def candidate(version,data):
    name=service.asset_name(version,'manager')
    return service.Candidate('manager',version,'v'+version,name,len(data),
                             hashlib.sha256(data).hexdigest(),
                             f'https://github.com/{service.REPO}/releases/download/v{version}/{name}')

class DownloadsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.home=Path(tmp.name)
        self.download=self.home/'Fichiers reçus';self.download.mkdir()
    @unittest.skipIf(os.name=='nt','Linux fixture')
    def test_xdg_redirect(self):
        with patch.dict(os.environ, {'XDG_DOWNLOAD_DIR':''}), patch.object(destination.subprocess,'check_output',return_value=str(self.download)+'\n') as cmd:
            self.assertEqual(destination.downloads_directory(home=self.home),self.download)
            self.assertEqual(cmd.call_args.args[0],['xdg-user-dir','DOWNLOAD'])
    @unittest.skipIf(os.name=='nt','Linux fixture')
    def test_xdg_config_when_command_missing(self):
        config=self.home/'.config';config.mkdir()
        (config/'user-dirs.dirs').write_text('XDG_DOWNLOAD_DIR="$HOME/Fichiers reçus"\n',encoding='utf-8')
        with patch.dict(os.environ,{'XDG_CONFIG_HOME':str(config),'XDG_DOWNLOAD_DIR':''}), patch.object(destination.subprocess,'check_output',side_effect=FileNotFoundError):
            self.assertEqual(destination.downloads_directory(home=self.home),self.download)
    @unittest.skipIf(os.name=='nt','Linux fixture')
    def test_xdg_no_execution(self):
        config=self.home/'.config';config.mkdir()
        sentinel=self.home/'sentinel'
        (config/'user-dirs.dirs').write_text(f'XDG_DOWNLOAD_DIR="$(touch {sentinel})"\n')
        with patch.dict(os.environ,{'XDG_CONFIG_HOME':str(config),'XDG_DOWNLOAD_DIR':''}), patch.object(destination.subprocess,'check_output',side_effect=FileNotFoundError):
            self.assertEqual(destination.downloads_directory(home=self.home),self.home)
        self.assertFalse(sentinel.exists())
    @unittest.skipIf(os.name=='nt','Linux fixture')
    def test_explicit_download_env(self):
        with patch.dict(os.environ,{'XDG_DOWNLOAD_DIR':str(self.download)}):
            self.assertEqual(destination.downloads_directory(home=self.home),self.download)
    def test_fallback(self):
        localized=self.home/'Téléchargements';localized.mkdir()
        with patch.object(destination,'_linux_downloads',return_value=self.home/'missing'), patch.object(destination,'_windows_downloads',return_value=self.home/'missing'):
            self.assertEqual(destination.downloads_directory(home=self.home),localized)
    def test_nonwritable_redirect(self):
        local=self.home/'Downloads';local.mkdir()
        with patch.object(destination,'_linux_downloads',return_value=self.download), patch.object(destination,'_windows_downloads',return_value=self.download), patch.object(destination.os,'access',side_effect=lambda p,m: p!=self.download):
            self.assertEqual(destination.downloads_directory(home=self.home),local)
    @unittest.skipUnless(os.name=='nt','Real Windows known folder API')
    def test_windows_known_folder(self):
        folder=destination._windows_downloads()
        self.assertTrue(folder and folder.is_absolute())
    def test_missing_personal_folder_refused(self):
        with patch.object(destination,'_linux_downloads',return_value=None), patch.object(destination,'_windows_downloads',return_value=None), patch.object(destination.os,'access',return_value=False):
            with self.assertRaises(OSError):
                destination.downloads_directory(home=self.home)

class LauncherMigrationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        for directory in ('certificat','configuration','diagnostics'):
            (self.root/directory).mkdir();(self.root/directory/'keep').write_bytes(directory.encode())
        (self.root/service.MARKER).touch()
        self.template=(ROOT/'packaging/Vanwa-Manager.py').read_bytes()

    def guard(self,_): return 'fixture'
    def protected(self):
        for directory in ('certificat','configuration','diagnostics'):
            self.assertEqual((self.root/directory/'keep').read_bytes(),directory.encode())

    def stage(self):
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            for n in update.REQUIRED:
                data=b'fixture'
                if n=='Manager/identity.py':data=b'VERSION="0.1.0-dev6"\n'
                if n=='Runtime/Windows/python.exe':data=b'MZfixture'
                z.writestr(n,data)
            z.writestr('Runtime/Linux/wheels/fixture.whl',b'wheel')
            z.writestr(update.LAUNCHER_MEMBER,self.template)
        data=out.getvalue();c=candidate('0.1.0-dev6',data)
        path=service.download_asset(c,self.root,guard=self.guard,opener=lambda _:io.BytesIO(data))
        payload=update.activate(c,path,self.root,'0.1.0-dev5',guard=self.guard,smoke=lambda _:None)
        self.assertFalse((self.root/update.ROOT_LAUNCHER).exists())
        return payload,path

    def test_create_explicit_and_idempotent(self):
        payload,_=self.stage()
        installed=update.install_root_launcher(self.root,payload,guard=self.guard)
        self.assertEqual(installed.read_bytes(),self.template)
        self.assertEqual(update.install_root_launcher(self.root,payload,guard=self.guard),installed)
        self.protected()
    def test_conflict_never_overwritten(self):
        payload,_=self.stage()
        target=self.root/update.ROOT_LAUNCHER;target.write_bytes(b'other')
        with self.assertRaises(FileExistsError):
            update.install_root_launcher(self.root,payload,guard=self.guard)
        self.assertEqual(target.read_bytes(),b'other');self.protected()
    def test_archive_tamper(self):
        payload,path=self.stage();path.write_bytes(b'different')
        with self.assertRaises(ValueError):
            update.install_root_launcher(self.root,payload,guard=self.guard)
        self.assertFalse((self.root/update.ROOT_LAUNCHER).exists());self.protected()
    def test_template_tamper(self):
        payload,_=self.stage();(payload/update.LAUNCHER_MEMBER).write_bytes(b'different')
        with self.assertRaises(ValueError):
            update.install_root_launcher(self.root,payload,guard=self.guard)
        self.assertFalse((self.root/update.ROOT_LAUNCHER).exists());self.protected()
    def test_remount_guard(self):
        payload,_=self.stage();calls=[0]
        def changed(_):
            calls[0]+=1
            return 'before' if calls[0]==1 else 'after'
        with self.assertRaises(RuntimeError):
            update.install_root_launcher(self.root,payload,guard=changed)
        self.assertFalse((self.root/update.ROOT_LAUNCHER).exists());self.protected()
    def test_running_base_does_not_migrate(self):
        payload,_=self.stage()
        with self.assertRaises(ValueError):
            update.install_root_launcher(self.root,self.root,guard=self.guard)
        self.assertFalse((self.root/update.ROOT_LAUNCHER).exists());self.protected()

class ShutdownSummaryTests(unittest.TestCase):
    def test_ata_recheck_journal_distinct_from_erase(self):
        from diagnostic_view import summary
        with tempfile.TemporaryDirectory() as work:
            p=Path(work)/'journal.jsonl'
            first={'event':'intervention.start','utc':'2026-01-01','severity':'INFO','data':{'environment':{'journal_kind':'ata_recheck'},'disk':{'model':'SSD TEST','serial':'FIXTURE'}}}
            end={'event':'intervention.end','severity':'INFO','data':{'status':'ATA_RECHECK_READY','retained':True,'success':False}}
            p.write_text(json.dumps(first)+'\n'+json.dumps(end)+'\n')
            self.assertIn('aucun effacement',summary(p)[3])

    def test_manual_shutdown_not_claimed_complete(self):
        from diagnostic_view import summary
        with tempfile.TemporaryDirectory() as work:
            p=Path(work)/'journal.jsonl'
            first={'event':'intervention.start','utc':'2026-01-01','severity':'INFO',
                   'data':{'environment':{'journal_kind':'manual_shutdown'},'disk':{'model':'Arrêt manuel','serial':'Sans objet'}}}
            for status,expected in [('SHUTDOWN_REQUEST_ACCEPTED','non confirmé'),('SHUTDOWN_CANCELLED','annulé'),('SHUTDOWN_FAILED','échec')]:
                last={'event':'intervention.end','severity':'WARNING','data':{'retained':True,'status':status}}
                p.write_text(json.dumps(first)+'\n'+json.dumps(last)+'\n')
                self.assertIn(expected,summary(p)[3])
            p.write_text(json.dumps(first)+'\n')
            self.assertIn('incomplet',summary(p)[3])

@unittest.skipIf(os.name=='nt','Linux packaging fixture')
class FreshLauncherTests(unittest.TestCase):
    def test_rollback_new_launcher_before_and_after_publication(self):
        builder=load_script('build-manager.py');installer=load_script('install-manager.py')
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work);dest=folder/'Vanwa clé avec espaces';dest.mkdir()
            (dest/'certificat').mkdir();(dest/'certificat/keep').write_bytes(b'protected')
            payload=builder.assemble(folder/'payload')
            (payload/'Runtime/Windows').mkdir(parents=True)
            (payload/'Runtime/Windows/python.exe').write_bytes(b'MZfixture')
            for mock in (patch.object(installer.shutil,'copyfileobj',side_effect=OSError('copy failure')),
                         patch.object(installer,'sync_directory',side_effect=OSError('sync failure'))):
                with mock, self.assertRaises(OSError):
                    installer.install(payload,dest,guard=lambda _:'fixture')
                self.assertEqual(set(p.name for p in dest.iterdir()),{'certificat'})
                self.assertEqual((dest/'certificat/keep').read_bytes(),b'protected')

    def test_build_install_launch_from_elsewhere_without_execute_bit(self):
        builder=load_script('build-manager.py'); installer=load_script('install-manager.py')
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work);dest=folder/'Vanwa clé avec espaces';dest.mkdir()
            (dest/'certificat').mkdir()
            payload=builder.assemble(folder/'payload')
            (payload/'Runtime/Windows').mkdir(parents=True)
            (payload/'Runtime/Windows/python.exe').write_bytes(b'MZfixture')
            self.assertFalse((payload/'Vanwa-Manager.py').exists(),'DEV5 refuses root zip member')
            installer.install(payload,dest,guard=lambda _:'fixture')
            launcher=dest/'Vanwa-Manager.py';launcher.chmod(0o600)
            result=subprocess.run([sys.executable,'-B',str(launcher),'--self-test'],cwd=folder,
                                  text=True,capture_output=True,check=True,timeout=60)
            self.assertIn('VANWA_MANAGER_SELF_TEST_OK=1',result.stdout)


class ManualExportTests(unittest.TestCase):
    def test_collision_and_partial_failure_preserve_source(self):
        from diagnostic_view import export_file
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work);source=folder/'origin.jsonl';output=folder/'out.jsonl'
            source.write_bytes(b'journal fixture')
            output.write_bytes(b'existing')
            with self.assertRaises(FileExistsError):
                export_file(source,output)
            self.assertEqual(output.read_bytes(),b'existing')
            output.unlink()
            with patch('diagnostic_view.os.fsync',side_effect=OSError('USB disconnected')):
                with self.assertRaises(OSError):
                    export_file(source,output)
            self.assertFalse(output.exists())
            self.assertEqual(source.read_bytes(),b'journal fixture')
            self.assertEqual(export_file(source,output).read_bytes(),source.read_bytes())

class FailureReportPdfTests(unittest.TestCase):
    def test_noncertified_report_export_keeps_original(self):
        from datetime import datetime, timezone
        from core import Disk
        from report_schema import create_report, serialize_report
        from report_storage import report_relative_path
        from manager import export_pdf
        from pypdf import PdfReader
        disk = Disk('/dev/fixture', 'Test', 'SSD test', 'TEST', 8192, 'SSD', 'sata', '8:1')
        now = datetime.now(timezone.utc)
        attempt = {'status':'not_started','code':'ATA_FROZEN','phase':'preflight',
                   'journal_id':'VANWA-DIAG-12345678-1234-1234-1234-123456789abc.jsonl'}
        doc = create_report(disk,None,{'Marque':'Test','Modèle':'Test','N° de série':'HOST'},
                            now,now,'Méthode native','BLOQUÉ','SSD gelé',
                            physical_attempt=attempt)
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work);source=folder/report_relative_path(doc);output=folder/'report.pdf'
            source.parent.mkdir(parents=True,exist_ok=True)
            source.write_text(serialize_report(doc),encoding='utf-8')
            before=source.read_bytes()
            export_pdf(source,output,{'nom':'Entreprise de recette'},folder)
            text=' '.join(page.extract_text() for page in PdfReader(output).pages)
            self.assertIn('NON CERTIFIÉ',text)
            self.assertIn('BLOQUÉ',text)
            self.assertEqual(source.read_bytes(),before)

if __name__=='__main__':
    unittest.main()
