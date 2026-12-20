"""Public diagnostics. Provider messages may contain credentials or conversation text."""

import json
import logging
from dataclasses import dataclass

import httpx
import openai

CODES = {
    "moderation_blocked": "安全基準により画像を生成できませんでした。",
    "invalid_api_key": "APIキーが無効です。管理者に認証設定の確認を依頼してください。",
    "insufficient_quota": "APIの利用枠が不足しています。残高と利用上限を確認してください。",
    "rate_limit_exceeded": "APIの呼び出し上限に達しました。少し待って再試行してください。",
    "model_not_found": "指定モデルが見つからないか、利用権限がありません。",
    "context_length_exceeded": "モデルの入力上限を超えました。入力や参照履歴を短くしてください。",
    "unsupported_parameter": "選択したモデルが対応していないパラメータです。",
    "unsupported_value": "選択したモデルが対応していない設定値です。",
    "invalid_value": "APIに渡した値が不正です。",
    "invalid_type": "APIに渡した値の型が不正です。",
    "invalid_request_error": "APIへのリクエストが不正です。入力と設定を確認してください。",
    "invalid_prompt": "プロンプトを処理できません。入力と固定人格を確認してください。",
    "invalid_tool_arguments": "ツール呼び出しの引数が不正です。",
    "invalid_function_parameters": "ツールのパラメータ定義が不正です。",
    "invalid_image": "画像の形式またはデータが不正です。",
    "content_filter": "コンテンツフィルターにより処理が停止されました。",
    "server_error": "API側で障害が発生しました。時間をおいて再試行してください。",
    "unsupported-authentication": "このX APIの操作には別の認証方式が必要です。",
}
STATUS = {
    400: "リクエストが不正です。入力と設定を確認してください。",
    401: "認証に失敗しました。管理者に認証設定の確認を依頼してください。",
    402: "サービスの残高または契約を確認してください。",
    403: "アクセスが拒否されました。認証方式と権限を確認してください。",
    404: "指定されたリソースが見つかりません。",
    408: "通信がタイムアウトしました。",
    413: "送信データが大きすぎます。",
    422: "入力内容を処理できませんでした。",
    429: "利用制限に達しました。時間をおいて再試行してください。",
}
PARAMETERS = {
    "temperature",
    "model",
    "max_tokens",
    "max_output_tokens",
    "max_completion_tokens",
    "tools",
    "input",
    "messages",
    "top_p",
    "tool_choice",
    "store",
}


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    message: str
    status: int | None = None

    def __str__(self):
        prefix = f"HTTP {self.status} / " if self.status else ""
        return f"[{prefix}{self.code}] {self.message}"


def _chain(exc):
    # Agent Framework may place the original exception in args[1].
    pending = [exc]
    seen = set()
    while pending and len(seen) < 16:
        error = pending.pop()
        if not isinstance(error, BaseException) or id(error) in seen:
            continue
        seen.add(id(error))
        yield error
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions[:16])
        pending.extend(error.args[:2])
        pending.extend(
            (
                getattr(error, "inner_exception", None),
                error.__cause__ or error.__context__,
            )
        )


def _http_error(error):
    status = getattr(error, "status_code", None) or getattr(error, "status", None)
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
    code = getattr(error, "code", None)
    param = getattr(error, "param", None)
    if isinstance(error, openai.APIError) and not code:
        code = error.type
    if error.args and isinstance(error.args[0], str) and error.args[0].startswith("{"):
        # X MCP supplies a JSON problem document as the tool exception message.
        try:
            problem = json.loads(error.args[0][:8192])
        except (ValueError, RecursionError):
            problem = None
        if isinstance(problem, dict) and isinstance(problem.get("type"), str):
            if problem["type"].startswith("https://api.x.com/2/problems/"):
                status = problem.get("status")
                code = problem["type"].rsplit("/", 1)[-1]
    if type(status) is not int or not 400 <= status <= 599:
        status = None
    if isinstance(code, str) and code in CODES:
        message = CODES[code]
    elif status:
        code = "HTTP_ERROR"
        message = STATUS.get(
            status,
            CODES["server_error"] if status >= 500 else "リクエストに失敗しました。",
        )
    else:
        return None
    if isinstance(param, str) and param in PARAMETERS:
        message += f"（対象 {param}）"
    return ErrorInfo(code, message, status)


def describe_error(exc):
    fallback = ErrorInfo("INTERNAL_ERROR", "処理中にエラーが発生しました。")
    if exc is None:
        return fallback
    for error in _chain(exc):
        if isinstance(
            error, (TimeoutError, httpx.TimeoutException, openai.APITimeoutError)
        ):
            return ErrorInfo(
                "TIMEOUT", "通信がタイムアウトしました。少し待って再試行してください。"
            )
        http = _http_error(error)
        if http:
            return http
        if isinstance(
            error, (ConnectionError, httpx.NetworkError, openai.APIConnectionError)
        ):
            fallback = ErrorInfo(
                "CONNECTION_ERROR", "外部サービスに接続できませんでした。"
            )
        elif isinstance(error, PermissionError):
            fallback = ErrorInfo(
                "PERMISSION_DENIED", "操作に必要な権限を確認してください。"
            )
        elif isinstance(error, ValueError) and error.args == (
            "入力を短くしてください。",
        ):
            return ErrorInfo("INPUT_TOO_LONG", "入力を短くしてください。")
    return fallback


def report_failure(guild, action, exc, fallback):
    """Report a partial failure without logging the provider's raw payload."""
    info = describe_error(exc)
    if info.code == "INTERNAL_ERROR":
        info = fallback
    if guild is not None:
        logging.getLogger("bot_for_fmj").warning(
            "%s %s",
            action,
            info,
            stacklevel=2,
            extra={
                "guild_id": guild,
                "diagnostic": info,
                "error_type": type(exc).__name__,
            },
        )
    return f"{action} {info}"
