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
    let mode = 'live';
    let connections = 0;
    let snapshots = 0;
    let active = 0;
    let peakActive = 0;
    const headers = {
        'Access-Control-Allow-Origin': '*',
        'Cache-Control': 'no-store'
    };
    const track = res => {
        active++;
        peakActive = Math.max(peakActive, active);
        res.once('close', () => { active--; });
    };
    const server = createServer((req, res) => {
        const endpoint = new URL(req.url, 'http://localhost').pathname;
        if (endpoint === '/capture') {
            snapshots++;
            track(res);
            const available = mode === 'fallback';
            setTimeout(() => {
                if (!res.destroyed) {
                    res.writeHead(available ? 200 : 503, {
                        ...headers, 'Content-Type': available ? 'image/jpeg' : 'text/plain'
                    }).end(available ? jpeg : 'offline');
                }
            }, 70);
            return;
        }
        if (endpoint !== '/stream') {
            res.writeHead(404, headers).end();
            return;
        }
        connections++;
        if (mode === 'fallback' || mode === 'offline') {
            res.writeHead(503, headers).end('stream unavailable');
            return;
        }
        track(res);
        res.writeHead(200, {...headers, 'Content-Type': 'multipart/x-mixed-replace; boundary=frame'});
        res.flushHeaders();
        const send = () => {
            if (mode === 'fallback' || mode === 'offline') {
                res.end();
                return;
            }
            if (mode === 'stall') return;
            res.write('--frame\r\nContent-Type: image/jpeg\r\nContent-Len');
            setTimeout(() => {
                if (res.destroyed || res.writableEnded) return;
                res.write('gth: ' + jpeg.length + '\r\n\r\n');
                res.write(jpeg.subarray(0, 40));
                res.write(jpeg.subarray(40));
                res.write('\r\n');
            }, 20);
        };
        send();
        const sender = setInterval(send, 200);
        res.once('close', () => clearInterval(sender));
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
        const image = "Array.from(document.images).find(e => e.classList.contains('sl23-cam-img'))";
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
        assert.equal(await evalPage("Boolean(" + input + ")"), false);
        await goTo('/camera');
        await waitPage("Boolean(" + input + ")", 'camera input');
        assert.equal(connections, 0);
        const enterAddress = value => evalPage("(() => { const el = " + input + "; el.value = " + JSON.stringify(value) + "; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); })()");
        const hasFrame = "Boolean((" + image + ")?.naturalWidth)";
        const hasStatus = label => "document.body.innerText.toLowerCase().includes(" + JSON.stringify(label.toLowerCase()) + ")";
        const waitVideo = () => waitPage(hasFrame + " && " + hasStatus('đang phát trực tiếp'), 'live status and rendered frame');
        await enterAddress(stream);
        await click('Lưu và xem');
        await waitVideo();
        const first = connections;

        mode = 'stall';
        await waitPage(hasStatus('đang nối lại') + " && " + hasFrame, 'stalled stream keeps last frame and reports reconnecting');
        mode = 'live';
        await poll(() => connections > first, 'automatic second MJPEG connection');
        await waitVideo();

        mode = 'fallback';
        await poll(() => snapshots >= 2, 'automatic capture fallback after repeated MJPEG failure', 28000);
        await waitPage(hasFrame + " && " + hasStatus('ảnh cập nhật định kỳ'), 'one capture frame and correct label');
        mode = 'offline';
        await waitPage(hasFrame + " && " + hasStatus('ảnh cũ'), 'stale last frame remains visible');
        mode = 'live';
        await click('Thử lại');
        await waitVideo();

        await goTo('/panel');
        await poll(() => active === 0, 'leaving Camera ends all in-flight requests');
        const ended = connections + snapshots;
        await new Promise(resolve => setTimeout(resolve, 1500));
        assert.equal(connections + snapshots, ended, 'no timer on lock page may reopen camera');
        assert.equal(peakActive, 1, 'camera requests are sequential');
        await goTo('/camera');
        await waitVideo();
        await click('Dừng');
        await poll(() => active === 0, 'Stop ends camera connection');
        console.log('PASS: split MJPEG frames, real stall/reconnect, last frame, sequential capture fallback, stale status, manual retry, navigation and autoplay');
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