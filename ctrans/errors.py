"""エラーの型。

「無言の失敗を作らない」(CLAUDE.md 第5節) ための土台。
推論サーバーが落ちているのか、モデルがロードされていないのか、
単に生成が遅くて待ちきれなかったのかは、利用者から見て打つ手がまるで違う。
同じ「翻訳できませんでした」に畳んでしまうと、直しようがなくなる。

各例外は hint を持つ。次に何をすればよいかを一行で持たせるためで、
CLI はこれをそのまま標準エラーへ出す。
"""


class TranslatorError(Exception):
    """この層が投げる例外の基底。"""

    #: プロセス終了コード。サブクラスで上書きする
    exit_code = 1

    def __init__(self, message, hint=""):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self):
        if self.hint:
            return f"{self.message}\n  → {self.hint}"
        return self.message


class ConfigError(TranslatorError):
    """設定ファイル・環境変数・引数の不備。推論を始める前に落とす。"""

    exit_code = 2


class ServerUnreachable(TranslatorError):
    """推論サーバーに TCP 接続できない。

    LM Studio が起動していない、ポートが違う、別マシンを指している、のいずれか。
    """

    exit_code = 3


class ModelNotLoaded(TranslatorError):
    """サーバーは応答するが、指定したモデルが使える状態にない。

    LM Studio 側でモデルをロードし忘れている場合がこれにあたる。
    設定のモデル名の綴り違いも同じ症状で出る。
    """

    exit_code = 4


class RequestTimeout(TranslatorError):
    """時間内に応答が返らなかった。

    phase で「接続まで到達しなかった」のか「接続はできたが生成が終わらない」のかを分ける。
    後者は単にモデルが重いだけのことが多く、待ち時間を延ばせば済む。
    """

    exit_code = 5

    def __init__(self, message, hint="", phase="read"):
        super().__init__(message, hint)
        self.phase = phase


class BadResponse(TranslatorError):
    """応答は返ったが、OpenAI 互換として解釈できない。"""

    exit_code = 6


class InputTooLarge(TranslatorError):
    """入力が上限を超えており、切り詰めも許可されていない。"""

    exit_code = 7
