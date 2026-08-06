"""CLI エントリーポイント。

サブコマンド:
  discover-urls   施設一覧から HP URL を探索して DB に保存
  fetch           URL から HTML を取得して DB に保存 (キャッシュ)
  extract         HTML を Claude API で解析して担当医を抽出
  export          DB の抽出結果を Excel に出力
  run             discover-urls → fetch → extract → export を一括実行
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from dotenv import find_dotenv

# 既定の load_dotenv() はインストール先 (site-packages) から上に辿るため、
# 実行ディレクトリの .env を確実に読むよう usecwd を指定する。
load_dotenv(find_dotenv(usecwd=True))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
# httpx はリクエストごとに INFO を出すため進捗ログが埋もれる
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

log = logging.getLogger(__name__)


def _get_anthropic():
    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        sys.exit("ANTHROPIC_API_KEY が設定されていません。.env を確認してください。")
    return anthropic.Anthropic(api_key=key)


async def _discover_urls(facilities, cache, limit: int | None):
    from .url_finder import find_url

    async with httpx.AsyncClient() as client:
        todo = [f for f in facilities if not cache.get_facility_url(f.id)[0]]
        if limit:
            todo = todo[:limit]
        log.info(f"URL 探索: {len(todo)} 施設")
        for i, f in enumerate(todo, 1):
            url, conf = await find_url(f, client)
            f.url = url
            f.url_confidence = conf
            cache.save_facility_url(f)
            status = url or "見つからず"
            log.info(f"[{i}/{len(todo)}] {f.name} → {status} ({conf})")


async def _fetch_pages(facilities, cache, limit: int | None):
    from .fetcher import fetch_doctor_pages

    async with httpx.AsyncClient() as client:
        todo = [f for f in facilities if f.url]
        if limit:
            todo = todo[:limit]
        log.info(f"ページ取得: {len(todo)} 施設")
        for i, f in enumerate(todo, 1):
            pages = await fetch_doctor_pages(f.url, client)
            for url, html in pages:
                cache.save_page(f.id, url, html)
            log.info(f"[{i}/{len(todo)}] {f.name}: {len(pages)} ページ取得")


def _extract_all(facilities, cache, limit: int | None):
    from .extractor import extract_from_pages

    client = _get_anthropic()
    fac_map = {f.id: f for f in facilities}
    todo = [f for f in facilities if f.url and not cache.get_extraction(f.id)]
    if limit:
        todo = todo[:limit]
    log.info(f"抽出: {len(todo)} 施設")

    for i, f in enumerate(todo, 1):
        rows = cache._conn.execute(
            "SELECT url, html_hash FROM pages WHERE facility_id=?", (f.id,)
        ).fetchall()
        if not rows:
            log.warning(f"[{i}/{len(todo)}] {f.name}: ページデータなし")
            continue

        # HTML を再フェッチせず、cache から html_hash だけ持っているので
        # 実際の HTML は再取得が必要。ここでは簡易的にキャッシュから呼ぶ。
        pages: list[tuple[str, str]] = []
        for url, _ in rows:
            try:
                html = asyncio.get_event_loop().run_until_complete(
                    _fetch_single(url)
                )
                if html:
                    pages.append((url, html))
            except Exception:
                pass

        result = extract_from_pages(f, pages, client)
        cache.save_extraction(result)
        log.info(
            f"[{i}/{len(todo)}] {f.name}: {len(result.doctors)} 医師 ({result.confidence})"
        )


async def _fetch_single(url: str) -> str | None:
    from .fetcher import fetch_page
    async with httpx.AsyncClient() as client:
        return await fetch_page(url, client)


def cmd_discover_urls(args):
    from .loader import load_directory
    from .cache import Cache

    cache = Cache(args.db)
    facilities = load_directory(args.input)
    log.info(f"{len(facilities)} 施設を読み込みました")
    asyncio.run(_discover_urls(facilities, cache, args.limit))
    cache.close()


def cmd_fetch(args):
    from .loader import load_directory
    from .cache import Cache

    cache = Cache(args.db)
    facilities = load_directory(args.input)
    for f in facilities:
        url, conf = cache.get_facility_url(f.id)
        f.url = url
        f.url_confidence = conf
    asyncio.run(_fetch_pages(facilities, cache, args.limit))
    cache.close()


def cmd_extract(args):
    from .loader import load_directory
    from .cache import Cache

    cache = Cache(args.db)
    facilities = load_directory(args.input)
    for f in facilities:
        url, conf = cache.get_facility_url(f.id)
        f.url = url
        f.url_confidence = conf
    _extract_all(facilities, cache, args.limit)
    cache.close()


def cmd_export(args):
    from .loader import load_directory
    from .cache import Cache
    from .writer import write_excel

    cache = Cache(args.db)
    facilities = load_directory(args.input)
    for f in facilities:
        url, conf = cache.get_facility_url(f.id)
        f.url = url
        f.url_confidence = conf
    fac_map = {f.id: f for f in facilities}

    results = cache.all_extractions()
    output = args.output
    write_excel(results, fac_map, output)
    log.info(f"Excel 出力完了: {output}  ({len(results)} 施設)")
    cache.close()


async def _run_all(args):
    from .loader import load_directory
    from .cache import Cache
    from .extractor import extract_from_pages
    from .fetcher import fetch_doctor_pages
    from .url_finder import find_url
    from .writer import write_excel

    cache = Cache(args.db)
    facilities = load_directory(args.input)
    log.info(f"{len(facilities)} 施設を読み込みました")

    if args.limit:
        facilities = facilities[: args.limit]

    # 1. URL 探索
    await _discover_urls(facilities, cache, None)
    for f in facilities:
        url, conf = cache.get_facility_url(f.id)
        f.url = url
        f.url_confidence = conf

    # 2. フェッチ
    async with httpx.AsyncClient() as client:
        sem = asyncio.Semaphore(5)

        async def fetch_and_cache(f):
            if not f.url:
                return
            async with sem:
                pages = await fetch_doctor_pages(f.url, client)
                for url, html in pages:
                    cache.save_page(f.id, url, html)

        await asyncio.gather(*[fetch_and_cache(f) for f in facilities])

    # 3. 抽出
    anthropic_client = _get_anthropic()
    for i, f in enumerate(facilities, 1):
        if not f.url:
            continue
        if cache.get_extraction(f.id):
            continue
        rows = cache._conn.execute(
            "SELECT url FROM pages WHERE facility_id=?", (f.id,)
        ).fetchall()
        pages = []
        async with httpx.AsyncClient() as client:
            for (url,) in rows:
                html = await fetch_page_cached(url, client)
                if html:
                    pages.append((url, html))
        result = extract_from_pages(f, pages, anthropic_client)
        cache.save_extraction(result)
        log.info(f"[{i}/{len(facilities)}] {f.name}: {len(result.doctors)} 医師")

    # 4. 出力
    fac_map = {f.id: f for f in facilities}
    results = cache.all_extractions()
    write_excel(results, fac_map, args.output)
    log.info(f"完了: {args.output}")
    cache.close()


async def fetch_page_cached(url: str, client: httpx.AsyncClient):
    from .fetcher import fetch_page
    return await fetch_page(url, client)


def cmd_run(args):
    asyncio.run(_run_all(args))


def _inspect_key(name: str, expected_prefix: str) -> list[str]:
    """キーの値そのものは出さずに、よくある設定ミスだけを指摘する。"""
    from dotenv import dotenv_values, find_dotenv

    problems: list[str] = []
    value = os.getenv(name, "")
    if not value:
        return ["未設定"]

    file_values = dotenv_values(find_dotenv(usecwd=True))

    if value != value.strip():
        problems.append("前後に空白が入っています")
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        problems.append("引用符ごと読み込まれています (.env では引用符は不要)")
    if "..." in v or v in (expected_prefix, expected_prefix + "..."):
        problems.append(".env.example のプレースホルダのままです")
    elif not v.startswith(expected_prefix):
        problems.append(f"'{expected_prefix}' で始まっていません")

    # シェルの環境変数は .env より優先されるため、古い値が残っていると .env を直しても効かない
    if name in file_values and file_values[name] and file_values[name] != value:
        problems.append(
            "シェルの環境変数が .env の値を上書きしています "
            f"(PowerShell で Remove-Item Env:\\{name} してから再実行)"
        )

    if not problems:
        problems.append(f"形式は正常 (長さ {len(v)}, {expected_prefix}... で始まる)")
    return problems


async def _check(args) -> int:
    """設定を1件ずつ検証する。どこが原因か切り分けるための診断。"""
    ok = True

    from dotenv import find_dotenv
    env_path = find_dotenv(usecwd=True)
    if env_path:
        print(f"[OK]   .env: {env_path}")
    else:
        print("[NG]   .env が見つかりません (copy .env.example .env で作成してください)")
        ok = False

    # 1. 入力ファイル
    from .loader import load_directory
    try:
        facilities = load_directory(args.input)
        print(f"[OK]   入力ファイル: {len(facilities)} 施設を読み込めました ({args.input})")
    except Exception as e:
        print(f"[NG]   入力ファイル: {e}")
        ok = False

    # 2. Anthropic
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        print("[NG]   ANTHROPIC_API_KEY: 未設定 (.env を確認してください)")
        ok = False
    else:
        try:
            import anthropic
            anthropic.Anthropic(api_key=key).messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=4,
                messages=[{"role": "user", "content": "hi"}],
            )
            print("[OK]   ANTHROPIC_API_KEY: 有効")
        except Exception as e:
            print(f"[NG]   ANTHROPIC_API_KEY: {type(e).__name__}")
            for p in _inspect_key("ANTHROPIC_API_KEY", "sk-ant-"):
                print(f"         - {p}")
            ok = False

    # 3. 検索バックエンド
    g_key, g_cse = os.getenv("GOOGLE_API_KEY", ""), os.getenv("GOOGLE_CSE_ID", "")
    async with httpx.AsyncClient() as client:
        if not g_key or not g_cse:
            missing = " / ".join(
                n for n, v in (("GOOGLE_API_KEY", g_key), ("GOOGLE_CSE_ID", g_cse)) if not v
            )
            print(f"[--]   Google Custom Search: 未設定 ({missing})")
        else:
            from .url_finder import _search_google
            try:
                results = await _search_google("長崎大学病院 長崎市", client)
            except Exception as e:
                results = []
                print(f"[NG]   Google Custom Search: 接続できません ({type(e).__name__})")
            if results:
                print(f"[OK]   Google Custom Search: 動作しました (例: {results[0]})")
            else:
                print("[NG]   Google Custom Search: 結果を取得できませんでした")
                for label, prefix in (("GOOGLE_API_KEY", "AIza"), ("GOOGLE_CSE_ID", "")):
                    for p in _inspect_key(label, prefix):
                        print(f"         - {label}: {p}")
                ok = False

        from .url_finder import _search_duckduckgo
        try:
            ddg = await _search_duckduckgo("長崎大学病院 長崎市", client)
        except Exception:
            ddg = []
        if ddg:
            print(f"[OK]   DuckDuckGo(予備): 動作しました (例: {ddg[0]})")
        else:
            print("[--]   DuckDuckGo(予備): 利用不可 (ボット判定。Google の設定を推奨)")

    if not (g_key and g_cse):
        print(
            "\n検索バックエンドが1つも使えないと URL 探索は全件失敗します。\n"
            "Google Custom Search の設定を強く推奨します。"
        )
    print("\n=> " + ("すべて OK。run を実行できます。" if ok else "上記 [NG] を解消してください。"))
    return 0 if ok else 1


def cmd_check(args):
    sys.exit(asyncio.run(_check(args)))


def main():
    # 共通オプションはサブコマンドの前後どちらにも書けるよう parents で共有する。
    # default=SUPPRESS にしておくと、指定がないときに set_defaults の値が上書きされない。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", type=Path, default=argparse.SUPPRESS, metavar="DIR",
                        help="XLS/XLSX が入ったディレクトリ (デフォルト: data/)")
    common.add_argument("--db", type=Path, default=argparse.SUPPRESS, metavar="FILE",
                        help="SQLite キャッシュ DB (デフォルト: hplist.db)")
    common.add_argument("--output", type=Path, default=argparse.SUPPRESS, metavar="FILE",
                        help="出力 Excel ファイル")
    common.add_argument("--limit", type=int, default=argparse.SUPPRESS, metavar="N",
                        help="処理施設数の上限 (テスト用)")

    parser = argparse.ArgumentParser(
        prog="hplist",
        description="長崎県医療機関 担当医師スクレイピングツール",
        parents=[common],
    )

    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover-urls", parents=[common], help="HP URL を自動探索")
    sub.add_parser("fetch", parents=[common], help="HP ページを取得")
    sub.add_parser("extract", parents=[common], help="Claude API で担当医を抽出")
    sub.add_parser("export", parents=[common], help="抽出結果を Excel に出力")
    sub.add_parser("run", parents=[common], help="全ステップを一括実行")
    sub.add_parser("check", parents=[common], help="API キーや入力ファイルの設定を診断")

    args = parser.parse_args()

    # SUPPRESS のため未指定の項目は namespace に存在しない。ここで既定値を補う。
    # (parser.set_defaults は parents で共有された action の default を書き換えてしまい、
    #  サブコマンドより前に指定した値がサブパーサに上書きされるため使わない)
    for key, default in (
        ("input", Path("data")),
        ("db", Path("hplist.db")),
        ("output", Path("out/doctors_nagasaki.xlsx")),
        ("limit", None),
    ):
        if not hasattr(args, key):
            setattr(args, key, default)

    {
        "discover-urls": cmd_discover_urls,
        "fetch": cmd_fetch,
        "extract": cmd_extract,
        "export": cmd_export,
        "run": cmd_run,
        "check": cmd_check,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
