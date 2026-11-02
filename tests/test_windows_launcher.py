"""Windows PowerShell 5.1 transport versus real Python validation, no media."""
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows launcher contract')


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@pytest.fixture
def setup(tmp_path):
    environment = dict(os.environ, QT_QPA_PLATFORM='windows', PYTHONDONTWRITEBYTECODE='1')
    for key in ('APPDATA','LOCALAPPDATA','TEMP','TMP'):
        directory=tmp_path / key
        directory.mkdir()
        environment[key]=str(directory)
    bootstrap=tmp_path / 'bootstrap'
    bootstrap.mkdir()
    bootstrap.joinpath('sitecustomize.py').write_bytes(Path(__file__).with_name('startup_folder_probe.py').read_bytes())
    result=tmp_path / 'result.json'
    environment.update(PYTHONPATH=str(bootstrap)+os.pathsep+str(ROOT/'src'),
                       MUSIC_RENAMER_B1_RESULT=str(result), MUSIC_RENAMER_B1_FOLDER='')
    return environment,result


def run_ps(arguments, environment, cwd):
    executable=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    script=("$ErrorActionPreference='Stop'; try { & "+literal(ROOT/'啟動 Music Renamer.ps1')+
            ' '+arguments+'; exit $LASTEXITCODE } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }')
    return subprocess.run([str(executable),'-NoProfile','-ExecutionPolicy','Bypass','-Command',script],
                          cwd=cwd,env=environment,input='',capture_output=True,text=True,timeout=25)


@pytest.mark.parametrize('case',['none','plain','unicode','trailing','double','root','special','percent',
                               'empty','quote','slash_quote'])
def test_ps51_transport_exact_argv(tmp_path,setup,case):
    environment,result=setup
    environment['MUSIC_RENAMER_B1_CAPTURE_ONLY']='1'
    value={
        'plain':str(tmp_path), 'unicode':str(tmp_path/'中文 歌曲'),
        'trailing':str(tmp_path/'中文 歌曲')+'\\', 'double':str(tmp_path/'中文 歌曲')+'\\\\',
        'root':tmp_path.anchor, 'special':str(tmp_path/"& (demo) ! 100% ^ '單引號'"),
        'percent':str(tmp_path/'%PATH%'), 'empty':'', 'quote':'D:\\invalid"name',
        'slash_quote':'D:\\invalid\\\\"name\\',
    }.get(case)
    arguments='' if case=='none' else '-Folder '+literal(value)
    completed=run_ps(arguments,environment,tmp_path)
    assert completed.returncode==0,(completed.stdout,completed.stderr)
    received=json.loads(result.read_text(encoding='utf-8'))
    expected=[] if case=='none' else ['--folder',value]
    assert received['argv']==expected
    assert received['raw_command_line']
    assert Path(received['executable'])==ROOT/'.venv/Scripts/python.exe'
    assert Path(received['cwd'])==ROOT
    (tmp_path/'transport-evidence.json').write_text(json.dumps(dict(caller=expected,received=received,
        exit_code=completed.returncode),ensure_ascii=False),encoding='utf-8')
    assert not list((tmp_path/'APPDATA').iterdir())


@pytest.mark.parametrize('case',['relative','missing','file','empty','quote','value','unknown'])
def test_real_validation_rejects_without_gui(tmp_path,setup,case):
    environment,result=setup
    file=tmp_path/'file'
    file.touch()
    arguments={
        'relative':"-Folder '.'", 'missing':'-Folder '+literal(tmp_path/'absent'),
        'file':'-Folder '+literal(file), 'empty':"-Folder ''", 'quote':"-Folder 'D:\\invalid\"name'",
        'value':'-Folder', 'unknown':'-NotAnOption',
    }[case]
    before=set(tmp_path.rglob('*'))
    completed=run_ps(arguments,environment,tmp_path)
    assert completed.returncode!=0
    if case not in ('value','unknown'):
        assert completed.returncode==2 and 'error:' in completed.stderr
    assert completed.stderr
    assert not result.exists()  # real app must reject before GUI/capture callback
    assert set(tmp_path.rglob('*'))==before
    (tmp_path/'validation-evidence.json').write_text(json.dumps(dict(
        case=case,exit_code=completed.returncode,stderr=completed.stderr
    ),ensure_ascii=False),encoding='utf-8')


@pytest.mark.parametrize('arguments',['-?','-Verbose','--unknown','--folder "D:\\Music"',
                                   '--folder "D:\\"','""','"a & (b) ! 100% ^"',
                                   '"a==b"','"[]"'])
def test_batch_refuses_all_arguments_before_python(tmp_path,setup,arguments):
    environment,result=setup
    environment['MUSIC_RENAMER_B1_CAPTURE_ONLY']='1'
    command=f'"{os.environ["COMSPEC"]}" /d /v:off /s /c ""{ROOT / "啟動 Music Renamer.bat"}" {arguments}"'
    before=set(tmp_path.rglob('*'))
    completed=subprocess.run(command,cwd=tmp_path,env=environment,input='',capture_output=True,text=True,timeout=25)
    assert completed.returncode==2,(completed.stdout,completed.stderr)
    assert 'The batch launcher accepts no arguments' in completed.stderr
    assert not result.exists()  # no Python application launch, even capture-only
    assert set(tmp_path.rglob('*'))==before
    (tmp_path/'batch-evidence.json').write_text(json.dumps(dict(
        arguments=arguments,exit_code=completed.returncode,stderr=completed.stderr
    ),ensure_ascii=False),encoding='utf-8')


def test_batch_admission_precedes_runtime_discovery(tmp_path,setup):
    environment,result=setup
    # A nonexistent runtime root distinguishes a local batch rejection from
    # merely forwarding -? to PowerShell and observing that Python did not run.
    environment['SYSTEMROOT']=str(tmp_path/'no-runtime')
    command=f'"{os.environ["COMSPEC"]}" /d /v:off /s /c ""{ROOT / "啟動 Music Renamer.bat"}" -?"'
    completed=subprocess.run(command,cwd=tmp_path,env=environment,input='',capture_output=True,text=True,timeout=10)
    assert completed.returncode==2
    assert 'The batch launcher accepts no arguments' in completed.stderr
    assert not result.exists()
