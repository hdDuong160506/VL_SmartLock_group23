const assert = require('node:assert/strict');
const {mkdtemp, mkdir, readFile, writeFile, symlink} = require('node:fs/promises');
const {spawn} = require('node:child_process');
const {createServer} = require('node:http');
const {tmpdir} = require('node:os');
const path = require('node:path');

const chromeExe = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const nodeRedExe = 'C:/Users/Admin/AppData/Roaming/npm/node_modules/node-red/red.js';
const installedScope = 'C:/Users/Admin/.node-red/node_modules/@flowfuse';
const poll = async (callback, label, timeout = 16000) => {
    const deadline = Date.now() + timeout;
    let lastError;
    while (Date.now() < deadline) {
        try {
            const value = await callback();
            if (value) return value;
        } catch (error) {
            lastError = error;
        }
        await new Promise(resolve => setTimeout(resolve, 150));
    }
    throw new Error('Timed out: ' + label + (lastError ? ' (' + lastError.message + ')' : ''));
};
const listen = server => new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => resolve(server.address().port));
});
const sparePort = async () => {
    const server = createServer();
    const port = await listen(server);
    await new Promise(resolve => server.close(resolve));
    return port;
};
const openCdp = async (url) => {
    const socket = new WebSocket(url);
    await new Promise((resolve, reject) => {
        socket.addEventListener('open', resolve, {once: true});
        socket.addEventListener('error', reject, {once: true});
    });
    let messageId = 0;
    const pending = new Map();
    socket.addEventListener('message', (event) => {
        const message = JSON.parse(event.data);
        if (!pending.has(message.id)) return;
        const {resolve, reject, timer} = pending.get(message.id);
        pending.delete(message.id);
        clearTimeout(timer);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result);
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
        const id = ++messageId;
        const timer = setTimeout(() => {
            pending.delete(id);
            reject(new Error('CDP call timed out: ' + method));
        }, 5000);
        pending.set(id, {resolve, reject, timer});
        socket.send(JSON.stringify({id, method, params}));
    });
    return {call, close: () => socket.close()};
};
async function main() {
    const project = path.resolve(process.argv[2]);
    const jpeg = await readFile(process.argv[3]);
    const dir = await mkdtemp(path.join(tmpdir(), 'smartlock-camera-runtime-'));
    const flow = JSON.parse(await readFile(path.join(project, 'node-red/SmartLock_Dashboard2_Local.json'), 'utf8'));
    const addon = JSON.parse(await readFile(path.join(project, 'node-red/SmartLock_Camera_OV3660.json'), 'utf8'));
    const ids = new Set(['tab', 'ui-base', 'ui-page', 'ui-theme', 'ui-group', 'ui-template']);
    const base = flow.filter(node => ids.has(node.type));
    const useSavedConfiguration = process.argv[4] === 'current';
    const lockPage = base.find(node => node.id === 'sl23_local_dash_page_20261205');
    const baseNode = base.find(node => node.id === lockPage.ui);
    const cameraPage = addon.find(node => node.type === 'ui-page');
    if (useSavedConfiguration) {
        const saved = JSON.parse(await readFile('C:/Users/Admin/.node-red/flows.json', 'utf8'));
        const savedLock = saved.find(node => node.id === lockPage.id);
        const savedBase = saved.find(node => node.id === savedLock.ui);
        baseNode.id = savedBase.id;
        baseNode.path = savedBase.path;
        lockPage.ui = savedLock.ui;
        cameraPage.ui = savedLock.ui;
    }
    for (const node of base) if (node.type === 'ui-template') node.wires = [[]];
    await writeFile(path.join(dir, 'flows.json'), JSON.stringify([...base, ...addon]));
    await writeFile(path.join(dir, 'settings.js'), "module.exports = { uiHost: '127.0.0.1', flowFile: 'flows.json', httpAdminRoot: false };");
    const moduleScope = path.join(dir, 'node_modules', '@flowfuse');
    await mkdir(moduleScope, {recursive: true});
    await symlink(path.join(installedScope, 'node-red-dashboard'), path.join(moduleScope, 'node-red-dashboard'), 'junction');
    await writeFile(path.join(dir, 'package.json'), JSON.stringify({
        name:'smartlock-camera-fixture', private:true, dependencies:{'@flowfuse/node-red-dashboard':'1.36.0'}
    }));
    let mode = 'jpeg';
    let connections = 0;
    let active = 0;
    const server = createServer((req, res) => {
        if (new URL(req.url, 'http://localhost').pathname !== '/stream') {
            res.writeHead(404).end();
            return;
        }
        connections++;
        if (mode === 'error') {
            res.writeHead(503, {'Content-Type':'text/plain'}).end('Camera disconnected');
            return;
        }
        if (mode === 'stalled') {
            active++;
            res.on('close', () => { active--; });
            return;
        }
        active++;
        res.writeHead(200, {
            'Content-Type':'multipart/x-mixed-replace; boundary=frame',
            'Cache-Control':'no-store'
        });
        const sendFrame = () => {
            res.write('--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ' + jpeg.length + '\r\n\r\n');
            res.write(jpeg);
            res.write('\r\n');
        };
        sendFrame();
        const timer = setInterval(sendFrame, 200);
        res.on('close', () => { clearInterval(timer); active--; });
    });
    const cameraPort = await listen(server);
    const runtimePort = await sparePort();
    const chromePort = await sparePort();
    const dashboard = 'http://127.0.0.1:' + runtimePort + baseNode.path + '/panel';
    const stream = 'http://127.0.0.1:' + cameraPort + '/stream';
    const runtime = spawn(process.execPath, [nodeRedExe, '--userDir', dir, '--settings', path.join(dir, 'settings.js'), '--port', String(runtimePort)], {windowsHide: true});
    let runtimeLog = '';
    runtime.stdout.on('data', buffer => { runtimeLog += buffer; });
    runtime.stderr.on('data', buffer => { runtimeLog += buffer; });
    let chrome;
    let cdp;
    try {
        await poll(async () => (await fetch(dashboard, {signal: AbortSignal.timeout(1500)})).ok, 'Dashboard HTTP page');
        chrome = spawn(chromeExe, ['--headless', '--no-first-run', '--no-default-browser-check', '--disable-extensions',
            '--remote-debugging-port=' + chromePort, '--user-data-dir=' + path.join(dir, 'chrome'), 'about:blank'],
            {stdio: 'ignore', windowsHide:true});
        const target = await poll(async () => {
            const response = await fetch('http://127.0.0.1:' + chromePort + '/json/list', {signal: AbortSignal.timeout(1500)});
            return (await response.json()).find(item => item.type === 'page' && item.webSocketDebuggerUrl);
        }, 'Chrome DevTools endpoint');
        cdp = await openCdp(target.webSocketDebuggerUrl);
        const evalPage = async expression => {
            const result = await cdp.call('Runtime.evaluate', {expression, returnByValue:true});
            if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
            return result.result.value;
        };
        await cdp.call('Page.navigate', {url: dashboard});
        const waitPage = (expr, label) => poll(() => evalPage(expr), label);
        const input = "Array.from(document.querySelectorAll('input')).find(e => e.type === 'url' || (e.placeholder || '').includes('/stream'))";
        const buttons = "Array.from(document.querySelectorAll('button'))";
        const button = label => buttons + ".find(e => e.textContent.trim() === " + JSON.stringify(label) + ")";
        const click = async label => {
            await waitPage("Boolean((" + button(label) + ") && !(" + button(label) + ").disabled)", 'enabled button ' + label);
            await evalPage(button(label) + '.click()');
        };
        const image = "Array.from(document.images).find(e => e.src.includes('/stream'))";
        const goTo = async suffix => {
            const link = "Array.from(document.querySelectorAll('a')).find(e => new URL(e.href, location.href).pathname === " + JSON.stringify(baseNode.path + suffix) + ")";
            if (!await evalPage("Boolean(" + link + ")")) {
                await evalPage("document.querySelector('button.v-app-bar-nav-icon')?.click()");
            }
            await waitPage("Boolean(" + link + ")", 'menu entry ' + suffix);
            await evalPage("(" + link + ").click()");
            await waitPage("location.pathname === " + JSON.stringify(baseNode.path + suffix), 'navigation to ' + suffix);
        };
        await waitPage("document.body.innerText.includes('Smart Lock')", 'existing lock dashboard');
        assert.equal(await evalPage("Boolean(" + input + ")"), false, 'Camera should be on its own page');
        await goTo('/camera');
        await waitPage("Boolean(" + input + ")", 'Camera page input');
        assert.equal(connections, 0, 'first visit should wait for a URL');
        const enterAddress = value => evalPage("(() => { const el = " + input + "; el.value = " + JSON.stringify(value) + "; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); })()");
        const waitVideo = () => waitPage("Boolean((" + image + ")?.naturalWidth) && document.body.innerText.includes('Đang phát trực tiếp')", 'live video and streaming status');
        await enterAddress(stream);
        await click('Lưu và xem');
        await waitVideo();
        assert.equal(active, 1);
        await goTo('/panel');
        await poll(() => active === 0, 'return to lock closes the stream');
        const seen = connections;
        assert.equal(await evalPage("Boolean(" + input + ")"), false);
        await goTo('/camera');
        await waitVideo();
        assert.ok(connections > seen, 'returning to Camera opens a fresh stream without a click');

        await click('Dừng');
        await poll(() => active === 0, 'Stop closes the stream');
        mode = 'stalled';
        await click('Lưu và xem');
        await poll(() => active === 1, 'request is active before the first image');
        await goTo('/panel');
        await poll(() => active === 0, 'navigation before first frame closes the pending connection', 4000);
        mode = 'jpeg';
        await goTo('/camera');
        await waitVideo();
        assert.equal(active, 1, 'only one connection after returning to Camera');
        const newAddress = 'http://localhost:' + cameraPort + '/stream';
        mode = 'error';
        await enterAddress(newAddress);
        await click('Lưu và xem');
        await waitPage("document.body.innerText.includes('Lỗi kết nối') && !(" + image + ")", 'failed stream reports the error');
        mode = 'jpeg';
        await click('Thử lại');
        await waitVideo();
        assert.equal(await evalPage("new URL((" + image + ").src).hostname"), 'localhost');
        await cdp.call('Page.reload');
        await waitVideo();
        await goTo('/panel');
        await poll(() => active === 0, 'leaving camera after reload closes the stream');
        console.log('PASS: ' + baseNode.path + '/camera via Dashboard menu, first setup, automatic playback, second address, error/retry, reload and cleanup');
    } catch (error) {
        console.error(runtimeLog.slice(-4500));
        throw error;
    } finally {
        cdp?.close();
        chrome?.kill();
        runtime.kill();
        server.closeAllConnections();
        server.close();
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });