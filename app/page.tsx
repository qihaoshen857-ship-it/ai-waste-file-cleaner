"use client";

import { useEffect, useMemo, useState } from "react";

type Level = "safe" | "review" | "keep";

type Candidate = {
  path: string;
  relative_path: string;
  name: string;
  kind: "file" | "directory";
  level: Level;
  score: number;
  size: number;
  modified: string;
  reasons: string[];
  protected: boolean;
};

type ScanResult = {
  scan_id: string;
  root: string;
  scanned_at: string;
  duration_ms: number;
  candidates: Candidate[];
  summary: Record<Level, { count: number; size: number }>;
};

type HistoryItem = {
  session_id: string;
  created_at: string;
  count: number;
  size: number;
  restored: boolean;
};

type QuickRoot = {
  label: string;
  path: string;
};

type HealthResult = {
  ok: boolean;
  allowed_base: string;
  quick_roots: QuickRoot[];
};

const API = "http://127.0.0.1:8768";

function formatBytes(bytes: number) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(
    units.length - 1,
    Math.floor(Math.log(bytes) / Math.log(1024)),
  );
  const value = bytes / 1024 ** index;
  return `${value >= 100 || index === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[index]}`;
}

function levelName(level: Level) {
  return { safe: "建议清理", review: "需复核", keep: "保留" }[level];
}

export default function Home() {
  const [root, setRoot] = useState("");
  const [quickRoots, setQuickRoots] = useState<QuickRoot[]>([]);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [activeLevel, setActiveLevel] = useState<Level>("safe");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState<"scan" | "trash" | "restore" | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [apiReady, setApiReady] = useState<boolean | null>(null);

  async function loadHistory() {
    try {
      const response = await fetch(`${API}/api/history`);
      if (!response.ok) throw new Error();
      const body = await response.json();
      setHistory(body.history ?? []);
      setApiReady(true);
    } catch {
      setApiReady(false);
    }
  }

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetch(`${API}/api/health`), fetch(`${API}/api/history`)])
      .then(async ([healthResponse, historyResponse]) => {
        if (!healthResponse.ok || !historyResponse.ok) throw new Error();
        const health = (await healthResponse.json()) as HealthResult;
        const historyBody = await historyResponse.json();
        return { health, historyBody };
      })
      .then(({ health, historyBody }) => {
        if (cancelled) return;
        setRoot(health.quick_roots?.[0]?.path || health.allowed_base);
        setQuickRoots(health.quick_roots ?? []);
        setHistory(historyBody.history ?? []);
        setApiReady(true);
      })
      .catch(() => {
        if (!cancelled) setApiReady(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function scan(nextNotice?: string) {
    setBusy("scan");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${API}/api/scan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ root }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "扫描失败");
      setResult(body);
      setRoot(body.root);
      setSelected(
        new Set(
          body.candidates
            .filter((item: Candidate) => item.level === "safe" && !item.protected)
            .map((item: Candidate) => item.path),
        ),
      );
      setActiveLevel("safe");
      setApiReady(true);
      setNotice(
        nextNotice ||
          `扫描完成：找到 ${body.summary.safe.count} 项高置信度废件，已为你勾选。`,
      );
    } catch (caught) {
      setApiReady(false);
      setError(caught instanceof Error ? caught.message : "扫描失败");
    } finally {
      setBusy(null);
    }
  }

  async function trashSelected() {
    if (!result || selected.size === 0) return;
    const count = selected.size;
    setBusy("trash");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${API}/api/trash`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scan_id: result.scan_id,
          paths: Array.from(selected),
        }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "清理失败");
      setSelected(new Set());
      await scan(`已将 ${body.count ?? count} 项移入废纸篓，可在下方撤销。`);
      await loadHistory();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "清理失败");
    } finally {
      setBusy(null);
    }
  }

  async function restore(sessionId: string) {
    setBusy("restore");
    setError("");
    setNotice("");
    try {
      const response = await fetch(`${API}/api/restore`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "撤销失败");
      setNotice(`已恢复 ${body.count} 项文件到原位置。`);
      await loadHistory();
      if (result) await scan(`已恢复 ${body.count} 项文件到原位置。`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "撤销失败");
    } finally {
      setBusy(null);
    }
  }

  const visible = useMemo(() => {
    if (!result) return [];
    const needle = query.trim().toLowerCase();
    return result.candidates.filter(
      (item) =>
        item.level === activeLevel &&
        (!needle ||
          item.relative_path.toLowerCase().includes(needle) ||
          item.reasons.some((reason) => reason.toLowerCase().includes(needle))),
    );
  }, [activeLevel, query, result]);

  const selectedSize = useMemo(() => {
    if (!result) return 0;
    const selectedPaths = selected;
    return result.candidates
      .filter((item) => selectedPaths.has(item.path))
      .reduce((sum, item) => sum + item.size, 0);
  }, [result, selected]);

  function toggle(path: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  function toggleVisible() {
    const selectable = visible.filter((item) => !item.protected).map((item) => item.path);
    const allSelected = selectable.length > 0 && selectable.every((path) => selected.has(path));
    setSelected((current) => {
      const next = new Set(current);
      selectable.forEach((path) => (allSelected ? next.delete(path) : next.add(path)));
      return next;
    });
  }

  const summary = result?.summary ?? {
    safe: { count: 0, size: 0 },
    review: { count: 0, size: 0 },
    keep: { count: 0, size: 0 },
  };

  return (
    <main>
      <header className="topbar">
        <div className="brand-mark" aria-hidden="true">净</div>
        <div>
          <p className="eyebrow">本地研究文件管家</p>
          <h1>AI 废文件清理助手</h1>
        </div>
        <div className={`status ${apiReady ? "online" : "offline"}`}>
          <span /> {apiReady === null ? "正在连接" : apiReady ? "仅本机运行" : "本地服务未启动"}
        </div>
      </header>

      <section className="hero">
        <div>
          <p className="kicker">SAFE CLEANUP DESK</p>
          <h2>先看清理由，再一键移除。</h2>
          <p className="hero-copy">
            识别 AI 生成的预览图、渲染目录、检查日志、临时浏览器数据与早期版本。
            高置信度废件默认勾选，原始资料和最终稿设有保护栏。
          </p>
        </div>
        <div className="safety-note">
          <span className="shield" aria-hidden="true">✓</span>
          <div>
            <strong>可恢复清理</strong>
            <p>所有文件先进入 macOS 废纸篓，清理记录保留原路径。</p>
          </div>
        </div>
      </section>

      <section className="scan-panel">
        <label htmlFor="root">要扫描的文件夹</label>
        <div className="scan-row">
          <input
            id="root"
            value={root}
            onChange={(event) => setRoot(event.target.value)}
            placeholder="启动本地服务后自动读取允许目录"
            spellCheck={false}
          />
          <button className="primary" onClick={() => scan()} disabled={busy !== null || !root.trim()}>
            {busy === "scan" ? "正在扫描…" : "开始扫描"}
          </button>
        </div>
        <div className="quick-roots" aria-label="常用目录">
          {quickRoots.map((entry) => (
            <button key={`${entry.label}:${entry.path}`} onClick={() => setRoot(entry.path)}>
              {entry.label}
            </button>
          ))}
        </div>
      </section>

      {(notice || error) && (
        <div className={`notice ${error ? "error" : "success"}`} role="status">
          {error || notice}
        </div>
      )}

      <section className="summary-grid" aria-label="扫描结果摘要">
        {(["safe", "review", "keep"] as Level[]).map((level) => (
          <button
            key={level}
            className={`summary-card ${level} ${activeLevel === level ? "active" : ""}`}
            onClick={() => setActiveLevel(level)}
          >
            <span className="summary-label">{levelName(level)}</span>
            <strong>{summary[level].count}</strong>
            <span>{formatBytes(summary[level].size)}</span>
          </button>
        ))}
      </section>

      <section className="workspace">
        <div className="workspace-head">
          <div>
            <p className="eyebrow">识别清单</p>
            <h3>{levelName(activeLevel)}</h3>
          </div>
          <div className="workspace-actions">
            <input
              className="search"
              placeholder="搜文件名或判定理由"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            {activeLevel !== "keep" && (
              <button className="ghost" onClick={toggleVisible} disabled={!visible.length}>
                全选当前
              </button>
            )}
          </div>
        </div>

        {!result ? (
          <div className="empty-state">
            <span aria-hidden="true">⌕</span>
            <h4>等待第一次扫描</h4>
            <p>选择一个研究目录，系统会先生成可解释清单，不会自动删除任何东西。</p>
          </div>
        ) : visible.length === 0 ? (
          <div className="empty-state compact">
            <h4>当前分类没有文件</h4>
            <p>这通常是好消息。</p>
          </div>
        ) : (
          <div className="file-list">
            {visible.map((item) => (
              <article className={`file-row ${item.level}`} key={item.path}>
                {activeLevel !== "keep" ? (
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={selected.has(item.path)}
                      disabled={item.protected}
                      onChange={() => toggle(item.path)}
                      aria-label={`选择 ${item.name}`}
                    />
                    <span />
                  </label>
                ) : (
                  <span className="keep-icon" aria-hidden="true">◇</span>
                )}
                <div className="file-main">
                  <div className="file-title-line">
                    <strong>{item.name}</strong>
                    <span className="kind">{item.kind === "directory" ? "文件夹" : "文件"}</span>
                    <span className={`score ${item.level}`}>{item.score} 分</span>
                  </div>
                  <p className="path">{item.relative_path}</p>
                  <div className="reasons">
                    {item.reasons.map((reason) => (
                      <span key={reason}>{reason}</span>
                    ))}
                  </div>
                </div>
                <div className="file-meta">
                  <strong>{formatBytes(item.size)}</strong>
                  <span>{item.modified}</span>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className="history">
        <div className="history-head">
          <div>
            <p className="eyebrow">可回滚</p>
            <h3>最近清理</h3>
          </div>
          <span>记录原路径，便于后悔时恢复</span>
        </div>
        {history.length === 0 ? (
          <p className="history-empty">还没有清理记录。</p>
        ) : (
          <div className="history-list">
            {history.slice(0, 6).map((item) => (
              <div className="history-row" key={item.session_id}>
                <div>
                  <strong>{item.created_at}</strong>
                  <span>
                    {item.count} 项 · {formatBytes(item.size)}
                  </span>
                </div>
                <button
                  className="ghost"
                  disabled={item.restored || busy !== null}
                  onClick={() => restore(item.session_id)}
                >
                  {item.restored ? "已恢复" : busy === "restore" ? "恢复中…" : "撤销清理"}
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {selected.size > 0 && (
        <aside className="cleanup-bar">
          <div>
            <span>已选 {selected.size} 项</span>
            <strong>{formatBytes(selectedSize)}</strong>
          </div>
          <button onClick={() => setSelected(new Set())} className="bar-clear">
            取消选择
          </button>
          <button className="danger" onClick={trashSelected} disabled={busy !== null}>
            {busy === "trash" ? "正在移入废纸篓…" : "一键移入废纸篓"}
          </button>
        </aside>
      )}
    </main>
  );
}
