#!/usr/bin/env python3
"""Check production startup with isolated IndexedDB fixtures.

Build into a scratch directory with `vite build --outDir <absolute-path>`.
Run with `uvx --with playwright python scripts/diagnose_frontend_startup.py
--build-dir <absolute-path> --browser <chromium-executable>`.

All API and WebSocket traffic stays in the test. No TwiCC backend runs.
Each case uses a new browser context. No user profile or drafts are read.

The seed is a version 11 database. Every seed except `empty` also holds the
leftovers of the removed ephemeral sessions (spec 2026-12-07 D5): a launched
entry with its draft message and a flagged in-flight send, an unsent ephemeral
draft with a flagged failed in-flight send, and an `ephemeralControls` record.
After an authenticated startup, the app upgrades the database to version 12 and
purges the launched entry. In the other modes, no hydration runs: the database
stays at version 11 with its leftovers.
"""

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError, sync_playwright


SEED_VERSION = 11
CURRENT_VERSION = 12
# The leftovers the authenticated startup purges: the launched entry (keyed by
# its id) and its in-flight send (keyed to its launch draft id).
PURGED_SESSION = "fixture-launched"
PURGED_SEND = "fixture-launched-send"
KEPT_SEND = "fixture-unsent-send"

SEED = """async ([kind, version]) => {
    const request = indexedDB.open('twicc', version);
    request.onupgradeneeded = () => {
        const db = request.result;
        for (const name of ['draftMessages', 'draftSessions', 'ephemeralControls',
            'inflightSends', 'asyncQuestionDrafts']) db.createObjectStore(name);
        for (const name of ['draftMedias', 'draftAttachments']) {
            const store = db.createObjectStore(name, { keyPath: 'id' });
            store.createIndex('sessionId', 'sessionId');
        }
        db.createObjectStore('codeComments', {
            keyPath: ['projectId', 'sessionId', 'filePath', 'source', 'sourceRef', 'lineNumber']
        });
        db.createObjectStore('pendingRequestDrafts', { keyPath: ['sessionId', 'requestId'] });
    };
    const db = await new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });
    if (kind !== 'empty') {
        const tx = db.transaction(['draftMessages', 'draftMedias', 'draftAttachments'], 'readwrite');
        tx.objectStore('draftMessages').put({ message: 'First preserved draft',
            mediaIds: ['fixture-media'] }, 'fixture-session');
        tx.objectStore('draftMessages').put({ message: 'Second preserved draft' }, 'fixture-second');
        if (kind === 'legacy') tx.objectStore('draftMedias').put({
            id: 'fixture-media', sessionId: 'fixture-session', name: 'fixture.txt',
            type: 'txt', mimeType: 'text/plain', data: 'Preserved attachment content', createdAt: 1
        });
        if (kind === 'modern') tx.objectStore('draftAttachments').put({
            id: 'fixture-media', sessionId: 'fixture-session', bucket: 'fixture-session',
            position: 0, name: 'fixture.txt', size: 28, mimeType: 'text/plain', kind: 'text'
        });
        await new Promise((resolve, reject) => {
            tx.oncomplete = resolve;
            tx.onerror = () => reject(tx.error);
        });
        // Ephemeral leftovers, as the removed feature stored them.
        const leftovers = db.transaction(['draftSessions', 'draftMessages', 'inflightSends',
            'ephemeralControls'], 'readwrite');
        const settings = { selected_model: null, permission_mode: null, effort: null,
            thinking_enabled: null, claude_in_chrome: null, fast_mode: null, context_max: null };
        const now = Date.now();
        // A launched entry, rekeyed to its canonical id: purged at load.
        leftovers.objectStore('draftSessions').put({ ...settings, projectId: 'fixture-project',
            provider: 'claude_code', title: 'Launched ephemeral run', draft: false, ephemeral: true,
            ephemeralPhase: 'done', ephemeralDraftId: 'fixture-launched-draft',
            ephemeralPrompt: { text: 'Private ephemeral prompt' },
            ephemeralResult: { text: 'Private ephemeral answer' } }, 'fixture-launched');
        leftovers.objectStore('draftMessages').put({ message: 'Private ephemeral prompt' }, 'fixture-launched');
        leftovers.objectStore('inflightSends').put({ sessionId: 'fixture-launched-draft',
            text: 'Private ephemeral prompt', ephemeral: true, sentAt: now }, 'fixture-launched-send');
        // An unsent ephemeral draft whose launch failed: kept as a normal draft.
        leftovers.objectStore('draftSessions').put({ ...settings, projectId: 'fixture-project',
            provider: 'claude_code', title: 'Unsent ephemeral draft', draft: true, ephemeral: true },
            'fixture-unsent');
        leftovers.objectStore('draftMessages').put({ message: 'Typed after the failed send' }, 'fixture-unsent');
        leftovers.objectStore('inflightSends').put({ sessionId: 'fixture-unsent',
            text: 'Failed ephemeral prompt', ephemeral: true, sentAt: now,
            failed: { code: 'send_failed', message: 'Not delivered', failedAt: now } }, 'fixture-unsent-send');
        leftovers.objectStore('ephemeralControls').put({ discard: false, canonicalId: 'fixture-launched' },
            'fixture-launched-draft');
        await new Promise((resolve, reject) => {
            leftovers.oncomplete = resolve;
            leftovers.onerror = () => reject(leftovers.error);
        });
    }
    db.close();
}"""

# Opens the current version, whatever it is: [key, value] pairs of every store.
SNAPSHOT = """async () => {
    const request = indexedDB.open('twicc');
    const db = await new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });
    const stores = {};
    await Promise.all(Array.from(db.objectStoreNames, name => new Promise((resolve, reject) => {
        const entries = [];
        const request = db.transaction(name).objectStore(name).openCursor();
        request.onsuccess = () => {
            const cursor = request.result;
            if (!cursor) {
                stores[name] = entries;
                resolve();
                return;
            }
            entries.push([cursor.primaryKey, cursor.value]);
            cursor.continue();
        };
        request.onerror = () => reject(request.error);
    })));
    const version = db.version;
    db.close();
    return { version, stores };
}"""


def by_key(entries, *excluded):
    """Map a snapshot store by key (a compound key becomes a tuple), without the excluded keys."""
    records = {tuple(key) if isinstance(key, list) else key: value for key, value in entries}
    return {key: value for key, value in records.items() if key not in excluded}


class BuildHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/__seed__":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Isolated startup fixture</title>")
            return
        self.path = path.removeprefix("/static") if path.startswith("/static/") else "/index.html"
        super().do_GET()

    def log_message(self, *_args):
        pass


def check_case(browser, origin, kind, mode, timeout, screenshot_dir):
    context = browser.new_context()
    calls = []
    errors = []
    bootstrap = {
        "settings": {},
        "settings_version": 1,
        "default_settings": {},
        "dev_mode": False,
        "uvx_mode": False,
        "twicc_launch_prefix": "twicc",
        "update_instructions": "",
        # The real bootstrap sends it; without it the app fetches /api/home-directory/.
        "home_directory": "/home/fixture",
        "claudeHybridEnabled": False,
        "workspaces": [],
        "terminal_config": {},
        "message_snippets": {},
        "seen_tips": {},
        "tips_manifest": {},
        "tips_default_enabled": False,
        "seen_help": {},
        "help_manifest": {},
        "providers": {},
        "disabledProvidersPresent": False,
        "disabledProviders": [],
        "providerStates": {},
    }

    def api(route):
        path = urlsplit(route.request.url).path
        calls.append(path)
        if path == "/api/auth/check/":
            route.fulfill(
                json={
                    "authenticated": mode != "login",
                    "password_required": mode == "login",
                    "access_denied": "remote" if mode == "denied" else None,
                }
            )
        elif path == "/api/bootstrap/":
            route.fulfill(status=503 if mode == "bootstrap-failure" else 200, json=bootstrap)
        elif path == "/api/composer-attachments/status/":
            # Another tab owns the upload: preserve the legacy payload and
            # exercise migration without starting a real upload.
            refs = route.request.post_data_json["refs"]
            route.fulfill(
                json={"statuses": [{**ref, "state": "uploading", "client_id": "other-tab:fixture"} for ref in refs]}
            )
        elif path == "/api/composer-attachments/touch/":
            route.fulfill(json={"ok": True})
        elif route.request.method == "HEAD" and path.startswith("/api/sessions/"):
            route.fulfill(status=200)
        elif path == "/api/home/":
            route.fulfill(json={"projects": [], "global_weekly_activity": []})
        elif path == "/api/projects/":
            route.fulfill(json=[])
        elif path == "/api/uploads/":
            route.fulfill(json={"uploads": []})
        elif path == "/api/sessions/":
            route.fulfill(json={"sessions": [], "has_more": False})
        elif path == "/api/projects/projectless/sessions/":
            # Same shape as the real project view: the covered project ids come with the page.
            route.fulfill(json={"sessions": [], "has_more": False, "scope_project_ids": ["projectless"]})
        elif path == "/api/artifact-bookmarks/":
            route.fulfill(json={"bookmarks": []})
        elif path == "/api/mcp/":
            route.fulfill(json={"connections": [], "requests": [], "config": {}, "protection": {}})
        elif path == "/api/home-directory/" and mode == "login":
            # No bootstrap before login: the app asks for the home directory, and the
            # real auth middleware refuses it.
            route.fulfill(status=401, json={"error": "Authentication required"})
        else:
            raise AssertionError(f"Unexpected API request: {route.request.method} {path}")

    context.route("**/api/**", api)
    context.route_web_socket("**/ws/**", lambda _socket: None)

    def asset(route):
        if route.request.url.startswith(origin + "/"):
            route.fallback()
        elif urlsplit(route.request.url).hostname == "ka-f.fontawesome.com":
            # Icons do not participate in startup. Keep the test offline.
            route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')
        else:
            errors.append(f"Unexpected external request: {route.request.url}")
            route.abort()

    context.route("**/*", asset)
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    try:
        page.goto(origin + "/__seed__")
        page.evaluate(SEED, [kind, SEED_VERSION])
        before = page.evaluate(SNAPSHOT)
        page.goto(origin + "/", wait_until="load")
        mounted = True
        try:
            if mode in ("denied", "bootstrap-failure"):
                text = "Access blocked" if mode == "denied" else "Backend unreachable"
                page.get_by_text(text, exact=True).wait_for(timeout=timeout)
            else:
                page.wait_for_function("!!document.querySelector('#app')?.__vue_app__", timeout=timeout)
                page.wait_for_function("document.querySelector('#app').innerText.trim().length > 0", timeout=timeout)
                if kind != "empty" and mode == "authenticated":
                    page.wait_for_function(
                        """() => {
                        const app = document.querySelector('#app').__vue_app__;
                        const data = app.config.globalProperties.$pinia._s.get('data');
                        return data.localState.attachmentRecords['fixture-session']?.['fixture-media']
                            && data.localState.draftMessages['fixture-session']?.message === 'First preserved draft'
                            && data.localState.draftMessages['fixture-second']?.message === 'Second preserved draft'
                            // Ephemeral leftovers: the unsent draft is a normal draft with its
                            // failed send; the launched entry never reaches the store.
                            && data.sessions['fixture-unsent']?.draft === true
                            && data.localState.draftMessages['fixture-unsent']?.message === 'Typed after the failed send'
                            && data.localState.failedSends['fixture-unsent']?.['fixture-unsent-send']?.text
                                === 'Failed ephemeral prompt'
                            && !data.sessions['fixture-launched'] && !data.sessions['fixture-launched-draft']
                            && !data.localState.draftMessages['fixture-launched'];
                    }""",
                        timeout=timeout,
                    )
        except TimeoutError:
            mounted = False
        after = page.evaluate(SNAPSHOT)
        before_stores, after_stores = before["stores"], after["stores"]
        assert before["version"] == SEED_VERSION, f"Seed at version {before['version']}"
        # Every draft message except the purged entry's is unchanged, whatever the mode.
        assert by_key(after_stores["draftMessages"], PURGED_SESSION) == by_key(
            before_stores["draftMessages"], PURGED_SESSION
        ), "Draft messages changed"
        assert after_stores["draftMedias"] == before_stores["draftMedias"], "Legacy payload changed"
        if mode != "authenticated":
            # No hydration and no upgrade without a successful bootstrap.
            assert after == before, "The database changed without a successful bootstrap"
        elif mounted:
            assert after["version"] == CURRENT_VERSION, f"Database at version {after['version']}"
            assert "ephemeralControls" not in after_stores, "The retired ephemeralControls store survived"
        if kind != "empty" and mode == "authenticated" and mounted:
            assert any(record["id"] == "fixture-media" for _key, record in after_stores["draftAttachments"])
            # The launched entry and its records are gone; the unsent draft is kept, flag included.
            assert PURGED_SESSION not in by_key(after_stores["draftMessages"]), "Launched draft message kept"
            assert by_key(after_stores["draftSessions"]) == by_key(before_stores["draftSessions"], PURGED_SESSION)
            sends = by_key(after_stores["inflightSends"])
            assert set(sends) == set(by_key(before_stores["inflightSends"], PURGED_SEND)), (
                f"In-flight sends: {set(sends)}"
            )
            assert sends[KEPT_SEND]["text"] == "Failed ephemeral prompt", "Failed send text changed"
            assert sends[KEPT_SEND]["failed"]["code"] == "send_failed", "Failed send lost its failure"
        expected_error = "Access blocked" if mode == "denied" else "Backend unreachable"
        unexpected = [
            error
            for error in set(errors)
            if not (mode in ("denied", "bootstrap-failure") and expected_error in error)
            and not (mode == "bootstrap-failure" and "503 (Service Unavailable)" in error)
            # The refused home-directory request of the login page (see `api`).
            and not (mode == "login" and "401 (Unauthorized)" in error)
        ]
        assert not unexpected, f"Unexpected JavaScript errors: {unexpected}"
        label = f"{mode}-{kind}"
        print(
            f"{label}: {'PASS' if mounted else 'FAIL (startup timeout)'}; "
            f"app children={page.locator('#app > *').count()}; errors={errors}; "
            f"version {before['version']} -> {after['version']}; "
            f"initial stores={ {key: len(value) for key, value in before_stores.items()} }; "
            f"final stores={ {key: len(value) for key, value in after_stores.items()} }; API={calls}",
            flush=True,
        )
        if screenshot_dir:
            page.screenshot(path=str(screenshot_dir / f"{label}.png"))
        return mounted
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--browser", help="Existing Chromium executable; otherwise use Playwright default")
    parser.add_argument("--timeout", type=int, default=10000, help="Startup timeout in milliseconds")
    parser.add_argument("--screenshot-dir", type=Path)
    args = parser.parse_args()
    if not (args.build_dir / "index.html").is_file():
        parser.error("--build-dir must contain a Vite production build")
    if args.screenshot_dir:
        args.screenshot_dir.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(BuildHandler, directory=str(args.build_dir)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.browser, headless=True, args=["--no-sandbox"])
            print(f"Browser: Chromium {browser.version}", flush=True)
            try:
                outcomes = [
                    check_case(browser, origin, kind, mode, args.timeout, args.screenshot_dir)
                    for kind, mode in [
                        ("empty", "authenticated"),
                        ("legacy", "authenticated"),
                        ("modern", "authenticated"),
                        ("legacy", "login"),
                        ("empty", "denied"),
                        ("empty", "bootstrap-failure"),
                    ]
                ]
            finally:
                browser.close()
        return 0 if all(outcomes) else 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    raise SystemExit(main())
