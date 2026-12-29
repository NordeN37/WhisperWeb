"""Self-contained desktop shell: Qt WebEngine + private offline FastAPI."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path


def resources() -> Path:
    if getattr(sys, 'frozen', False):
        exe = Path(sys.executable).resolve()
        return exe.parent.parent / 'Resources' if sys.platform == 'darwin' else exe.parent
    return Path(__file__).resolve().parents[1]


def model_paths(root: Path):
    model = root / 'models' / 'whisper'
    if not model.is_dir():
        candidates = sorted((root / 'models').glob('models--*/snapshots/*'))
        model = next((p for p in candidates if (p / 'model.bin').is_file()), model)
    diar = root / 'models' / 'diarization'
    for p in (model/'model.bin', model/'config.json', model/'tokenizer.json', diar/'embedding.onnx', diar/'segmentation.onnx'):
        if not p.is_file():
            raise RuntimeError(f'В комплекте отсутствует {p}')
    return model, diar


def data_dir() -> Path:
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'Whisper Desktop'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'Whisper Desktop'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local'/'share')/'whisper-desktop'


def configure(root: Path, token: str, port: int, data: Path | None = None):
    model, diar = model_paths(root)
    if getattr(sys, 'frozen', False):
        ffmpeg = root / 'tools' / ('ffmpeg.exe' if sys.platform=='win32' else 'ffmpeg')
    else:
        import imageio_ffmpeg
        ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe())
    if not ffmpeg.is_file():
        raise RuntimeError('В комплекте отсутствует FFmpeg')
    import ctranslate2
    supported = ctranslate2.get_supported_compute_types('cpu')
    compute = 'int8' if 'int8' in supported else 'float32'
    os.environ.update(WHISPER_FFMPEG_EXE=str(ffmpeg), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
        WHISPER_DESKTOP='1', WHISPER_HOST='127.0.0.1', WHISPER_PORT=str(port), WHISPER_API_TOKEN=token,
        WHISPER_MODEL=str(model), WHISPER_MODELS_DIR=str(model.parent), WHISPER_DIARIZATION_DIR=str(diar),
        WHISPER_DATA_DIR=str(data or data_dir()), WHISPER_DEVICE='cpu', WHISPER_COMPUTE_TYPE=compute,
        WHISPER_RETENTION_HOURS='0', WHISPER_CORS_ORIGINS='', WHISPER_PRELOAD='false')


def connection_token(storage: Path) -> str:
    storage.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=storage/'mcp-token.txt'
    if path.is_file():
        token=path.read_text(encoding='ascii').strip()
        if len(token)>=32:
            if os.name!='nt': path.chmod(0o600)
            return token
    token=secrets.token_urlsafe(32)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w',encoding='ascii') as f:f.write(token+'\n')
    if os.name!='nt':path.chmod(0o600)
    return token


def serve(root: Path, storage: Path | None = None, ephemeral: bool = False):
    storage=storage or data_dir()
    port=0 if ephemeral else int(os.environ.get('WHISPER_DESKTOP_PORT','8200'))
    if not ephemeral and not 1024<=port<=65535:raise RuntimeError('Недопустимый локальный порт Whisper Desktop')
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1',port)); sock.listen(128)
    except OSError as exc:
        sock.close();raise RuntimeError(f'Порт {port} занят. Закрой другой экземпляр или выбери WHISPER_DESKTOP_PORT.') from exc
    port=sock.getsockname()[1]
    token=connection_token(storage)
    configure(root, token, port, storage)
    import uvicorn
    from app.main import app
    server=uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_config=None, timeout_keep_alive=120, loop='asyncio', http='h11'))
    thread=threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
    thread.start()
    for _ in range(150):
        if server.started:
            return server, thread, port, token
        if not thread.is_alive():break
        time.sleep(.1)
    raise RuntimeError('Локальный сервер не запустился')


def smoke(root: Path, path: Path):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        configure(root,'test',0,Path(d)/'data')
        from app import audio, diarization
        from app.config import settings
        from app.engine import Engine, TranscribeOptions
        out=Path(d)/'audio.flac'
        duration=audio.to_flac(path,out)
        enhanced=Path(d)/'enhanced.flac'; audio.enhance_speech(out,enhanced)
        result=Engine(settings).transcribe(enhanced,TranscribeOptions(language=None),duration)
        turns=diarization.diarize(enhanced,settings.diarization_dir,0,lambda _:None,lambda:False)
        text=result['text']; result=diarization.associate(result,turns)
        print(json.dumps({'text':text,'duration':duration,'speakers':result['speaker_count'],'bundle':str(root)},ensure_ascii=False),flush=True)
        if not text or not turns: raise RuntimeError('Smoke test produced no speech')


def window(root: Path, verify: bool = False):
    from PySide6.QtCore import QUrl, QByteArray, QLockFile, QTimer
    from PySide6.QtWidgets import QApplication, QMainWindow, QFileDialog, QMessageBox, QDialog, QVBoxLayout, QLabel, QLineEdit, QPushButton, QPlainTextEdit, QToolBar
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineUrlRequestInterceptor, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    app=QApplication(sys.argv[:1]); app.setApplicationName('Whisper Desktop')
    import tempfile
    test_storage=tempfile.TemporaryDirectory(prefix="whisper-window-test-") if verify else None
    storage=Path(test_storage.name) if test_storage else data_dir(); storage.mkdir(parents=True,exist_ok=True,mode=0o700)
    lock=QLockFile(str(storage/'desktop.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None,'Whisper Desktop','Приложение уже запущено.');return 0
    try:
        server, thread, port, token=serve(root,storage,ephemeral=verify)
    except Exception as exc:
        QMessageBox.critical(None,'Whisper Desktop',str(exc));return 1
    if verify:
        import urllib.request
        url=f'http://127.0.0.1:{port}/mcp/'
        def mcp_call(method, params):
            body=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode()
            req=urllib.request.Request(url,data=body,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-03-26'})
            with urllib.request.urlopen(req,timeout=10) as r:return json.load(r)['result']
        try:
            mcp_call('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'window-test','version':'1'}})
            names={t['name'] for t in mcp_call('tools/list',{})['tools']}
            assert {'transcribe_file','list_jobs','get_transcript'} <= names
            print('MCP_PROTOCOL_TEST: True',flush=True)
        except Exception as exc:
            print(f'MCP_PROTOCOL_TEST failed: {exc}',flush=True);server.should_exit=True;thread.join(timeout=3);return 5
    class LocalOnly(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url=info.requestUrl()
            if url.scheme() in ('http','https'):
                if url.scheme()=='http' and url.host()=='127.0.0.1' and url.port()==port:
                    info.setHttpHeader(QByteArray(b'X-Api-Token'),QByteArray(token.encode()))
                else: info.block(True)
    profile=QWebEngineProfile(app); guard=LocalOnly(profile);profile.setUrlRequestInterceptor(guard)
    view=QWebEngineView(); page=QWebEnginePage(profile, view); view.setPage(page)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,True)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanPaste,True)
    def download(req):
        default=Path.home()/'Downloads'/req.suggestedFileName()
        path,_=QFileDialog.getSaveFileName(view,'Сохранить расшифровку',str(default))
        if path:
            dest=Path(path); req.setDownloadDirectory(str(dest.parent));req.setDownloadFileName(dest.name);req.accept()
        else: req.cancel()
    profile.downloadRequested.connect(download)
    win=QMainWindow();win.setWindowTitle('Whisper Desktop');win.resize(1240,820);win.setMinimumSize(780,540);win.setCentralWidget(view)
    def mcp_settings():
        dialog=QDialog(win);dialog.setWindowTitle('MCP · Подключение ИИ');dialog.resize(600,380)
        layout=QVBoxLayout(dialog)
        url=f'http://127.0.0.1:{port}/mcp/'
        layout.addWidget(QLabel('MCP доступен, пока приложение открыто. Только на этом компьютере.'))
        address=QLineEdit(url);address.setReadOnly(True);layout.addWidget(QLabel('Адрес MCP'));layout.addWidget(address)
        key=QLineEdit(token);key.setReadOnly(True);key.setEchoMode(QLineEdit.EchoMode.Password);layout.addWidget(QLabel('Токен доступа'));layout.addWidget(key)
        reveal=QPushButton('Показать / скрыть токен');reveal.clicked.connect(lambda: key.setEchoMode(QLineEdit.EchoMode.Normal if key.echoMode()==QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password));layout.addWidget(reveal)
        copykey=QPushButton('Скопировать токен');copykey.clicked.connect(lambda:app.clipboard().setText(token));layout.addWidget(copykey)
        cfg=json.dumps({'mcpServers':{'whisper':{'type':'http','url':url,'headers':{'Authorization':'Bearer '+token}}}},ensure_ascii=False,indent=2)
        copycfg=QPushButton('Скопировать MCP JSON для Claude Code');copycfg.clicked.connect(lambda:app.clipboard().setText(cfg));layout.addWidget(copycfg)
        layout.addWidget(QLabel('Не публикуйте токен. Для Codex используйте URL и Bearer-токен из настроек MCP.'))
        close=QPushButton('Закрыть');close.clicked.connect(dialog.accept);layout.addWidget(close);dialog.exec()
    bar=QToolBar('Подключения',win);bar.setMovable(False);win.addToolBar(bar);bar.addAction('MCP',mcp_settings)
    if verify:
        def check_loaded(ok):
            if not ok: app.exit(2); return
            def result(value):
                print(f'WINDOW_TEST: {value}',flush=True)
                app.exit(0 if value else 3)
            QTimer.singleShot(800,lambda:page.runJavaScript("!!document.querySelector('#file') && !!document.querySelector('#enhance') && document.querySelector('#engine').textContent.includes('large-v3-turbo')",result))
        view.loadFinished.connect(check_loaded)
        QTimer.singleShot(20000,lambda:app.exit(4))
    view.setUrl(QUrl(f'http://127.0.0.1:{port}/'));win.show()
    rc=app.exec()
    server.should_exit=True; thread.join(timeout=3)
    # Closing the window must not leave the private process/model running.
    if thread.is_alive(): os._exit(rc)
    lock.unlock()
    return rc


if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    parser=argparse.ArgumentParser();parser.add_argument('--self-test',type=Path);parser.add_argument('--window-test',action='store_true');args=parser.parse_args()
    root=resources()
    if not getattr(sys,'frozen',False): sys.path.insert(0,str(root))
    if args.self_test: smoke(root,args.self_test)
    else: raise SystemExit(window(root,args.window_test))
