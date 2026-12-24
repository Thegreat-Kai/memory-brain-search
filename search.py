#!/usr/bin/env python3
"""本地记忆大脑: sqlite FTS5 (trigram) 全文检索, 零付费零外传。
用法:
  python3 search.py index            # 建/重建索引
  python3 search.py "三星为什么买"    # 查询 (默认)
  python3 search.py query "头条收益" -n 10
"""
import os, re, sqlite3, sys, datetime, pathlib

HOME = pathlib.Path.home()
DB = HOME / "workspace/memory-brain/brain.db"
SOURCES = [
    HOME / "MEMORY.md",
    HOME / "memory",
    HOME / "workspace/goals/quant-trading-system-build/hidden_files",
    HOME / "workspace/toutiao",
    HOME / "workspace/makefun",
]
TEXT_EXT = {".md", ".txt", ".json", ".jsonl", ".csv", ".log", ".py", ".js", ".mjs", ".ts", ".html", ".yaml", ".yml", ".toml", ".sh"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "screenshots", "minute-data-2026-12-18"}
SKIP_NAME = re.compile(r"(keypair|credential|secret|password|token|\.env|private|claim)", re.I)
MAX_BYTES = 2_000_000

def iter_files():
    for src in SOURCES:
        if src.is_file():
            yield src
        elif src.is_dir():
            for root, dirs, files in os.walk(src):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for f in files:
                    p = pathlib.Path(root) / f
                    if p.suffix.lower() in TEXT_EXT and not SKIP_NAME.search(f):
                        yield p

def chunks(text):
    # 按段落切, 合并到 ~700 字一块
    buf = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(buf) + len(para) > 700 and buf:
            yield buf
            buf = para
        else:
            buf = (buf + "\n" + para) if buf else para
        while len(buf) > 1400:
            yield buf[:1400]
            buf = buf[1200:]
    if buf:
        yield buf

def build():
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.exists():
        DB.unlink()
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE docs(id INTEGER PRIMARY KEY, path TEXT, date TEXT, text TEXT)")
    con.execute("CREATE VIRTUAL TABLE fts USING fts5(text, content=docs, content_rowid=id, tokenize='trigram', detail=none, columnsize=0)")
    nfiles = nchunks = nbytes = skipped = 0
    for p in iter_files():
        try:
            if p.stat().st_size > MAX_BYTES:
                skipped += 1
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            skipped += 1
            continue
        if not text.strip():
            continue
        date = datetime.date.fromtimestamp(p.stat().st_mtime).isoformat()
        rel = str(p.relative_to(HOME))
        got = False
        for c in chunks(text):
            cur = con.execute("INSERT INTO docs(path,date,text) VALUES(?,?,?)", (rel, date, c))
            con.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, c))
            nchunks += 1
            got = True
        if got:
            nfiles += 1
            nbytes += len(text.encode())
    con.commit()
    con.close()
    print(f"索引完成: {nfiles} 文件, {nchunks} 片段, 文本 {nbytes/1e6:.1f} MB, 跳过 {skipped} (大文件/读不了)")
    print(f"数据库: {DB} ({DB.stat().st_size/1e6:.1f} MB)")

STOP = {"为什么", "什么", "怎么", "的", "了", "是", "吗", "呢"}
def query_terms(q):
    terms = []
    for seq in re.findall(r"[一-鿿]+", q):
        if seq in STOP:
            continue
        if len(seq) <= 2:
            terms.append(seq)
        else:
            terms += [seq[i:i+2] for i in range(len(seq) - 1)]
    terms += re.findall(r"[A-Za-z0-9._-]{2,}", q)
    # 去停用二元组
    return [t for t in dict.fromkeys(terms) if t not in STOP]

def search(q, limit=8):
    if not DB.exists():
        print("还没建索引, 先跑: python3 search.py index")
        return
    terms = query_terms(q)
    con = sqlite3.connect(DB)
    cand = {}
    # FTS trigram 候选 (≥3字词)
    tri = [t for t in re.findall(r"[一-鿿]{3,}|[A-Za-z0-9._-]{3,}", q)]
    for t in tri:
        try:
            for (rid,) in con.execute("SELECT rowid FROM fts WHERE fts MATCH ? LIMIT 300", (f'"{t}"',)):
                cand[rid] = cand.get(rid, 0) + 2
        except sqlite3.Error:
            pass
    # 二元组 LIKE 候选
    for t in terms:
        for (rid,) in con.execute("SELECT id FROM docs WHERE text LIKE ? LIMIT 300", (f"%{t}%",)):
            cand[rid] = cand.get(rid, 0) + 1
    if not cand:
        print(f"没找到: {q}")
        return
    scored = []
    for rid in cand:
        path, date, text = con.execute("SELECT path,date,text FROM docs WHERE id=?", (rid,)).fetchone()
        hits = sum(text.count(t) for t in terms)
        cover = sum(1 for t in terms if t in text)
        score = cover * 10 + min(hits, 20) + cand[rid]
        if q in text:
            score += 30
        scored.append((score, path, date, text))
    scored.sort(reverse=True)
    seen = set()
    shown = 0
    for score, path, date, text in scored:
        if path in seen and shown >= 3:
            continue
        seen.add(path)
        # 片段: 找第一个命中词上下文
        pos = min([text.find(t) for t in terms if text.find(t) >= 0] or [0])
        snip = text[max(0, pos - 60):pos + 160].replace("\n", " ")
        print(f"\n[{date}] {path}  (score {score})")
        print(f"  …{snip}…")
        shown += 1
        if shown >= limit:
            break
    con.close()

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
    elif args[0] == "index":
        build()
    else:
        if args[0] == "query":
            args = args[1:]
        limit = 8
        if "-n" in args:
            i = args.index("-n")
            limit = int(args[i + 1])
            args = args[:i] + args[i + 2:]
        search(" ".join(args), limit)
