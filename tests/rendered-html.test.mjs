import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

async function render() {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);

  return worker.fetch(
    new Request("http://localhost/", {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );
}

test("server-renders the local cleanup desk", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>AI 废文件清理助手<\/title>/i);
  assert.match(html, /AI 废文件清理助手/);
  assert.match(html, /先看清理由/);
  assert.match(html, /可恢复清理/);
  assert.match(html, /开始扫描/);
  assert.doesNotMatch(html, /Your site is taking shape|codex-preview/i);
});

test("keeps the filesystem safety contract visible in source", async () => {
  const [api, page, layout, packageJson] = await Promise.all([
    readFile(new URL("../local_api.py", import.meta.url), "utf8"),
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/layout.tsx", import.meta.url), "utf8"),
    readFile(new URL("../package.json", import.meta.url), "utf8"),
  ]);

  assert.match(api, /HOST = "127\.0\.0\.1"/);
  assert.match(api, /CONFIG_PATH = PROJECT_DIR \/ "config\.local\.json"/);
  assert.match(api, /AI_CLEANER_ROOT/);
  assert.match(api, /TRASH_ROOT = Path\.home\(\) \/ "\.Trash"/);
  assert.match(api, /def restore_session/);
  assert.match(page, /需复核/);
  assert.match(page, /原始资料和最终稿设有保护栏/);
  assert.match(layout, /lang="zh-CN"/);
  assert.doesNotMatch(packageJson, /react-loading-skeleton/);
  assert.doesNotMatch(`${api}\n${page}`, /\/Users\//);
});
