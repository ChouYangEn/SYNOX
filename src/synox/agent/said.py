"""
工具呼叫之前寫的字不掉、停在核准卡那一輪先送 AI 已經寫的字（docs/adr/0054，config 的 agent.keep_text）。

模型常常先寫一段答案、接著呼叫工具（「兩個問題的答案是……；我順便幫你記下來」），最後只回一句「記好了」。
以前同一步裡那段字只進這一輪的 messages、不給人看——人沒看到答案，AI 卻以為他看過了。停在核准卡的那一輪也一樣，
AI 說的話整段丟掉，只記「已送出確認卡」。

- 有工具呼叫的那一步寫的字先收著（loop 的 TurnState.earlier／current）。這一輪結束時：
  - 一般回答（E13）、做不到（E14）：收著的字放在那一則前面一起送（一則，經 say）；
  - 停在核准卡（E15）：**卡送出之前**先送（跟 ADR 0050 的「答案 → 面板 → 核准卡」同一個方向）。
- 前幾步的字只留最後一段；結尾的預告句（claims.progress_only：「我幫你記下來。」）剪掉、留下前面的答案，
  剪完太短（MIN_EARLIER 字以下）或整段都是預告（「我先幫你查一下。」）的不放；
  出卡／做不到那一步自己的字不管長短都算
  （那就是 AI 在這一輪最後說的話）。已經包含在最後那則裡的不重複。
- 每一段都要過跟最後回答同一套完成宣稱／未來承諾的閘門（loop.claim_verdict，證據帳本用當下的）：被擋的那一段不送，
  不會因為「是之前寫的」就繞過閘門。出卡之前那一則：還沒按的卡不算證據，完成宣稱檢查不分來源一律開。
- 其他出口（步數用完、連續失敗、叫不動、叫停…）照舊不送收著的字。關掉 agent.keep_text＝跟以前一字不差。
"""

from __future__ import annotations

from typing import Iterable, List

MIN_EARLIER = 60          # 前幾步寫的字至少這麼長才算「答案的一部分」（更短的是過場旁白）


_SENTENCE_END = "。！？!?\n"


def drop_trailing_promise(text: str) -> str:
    """結尾是預告（claims.progress_only：「我幫你記下來。」「接下來我幫你排進行事曆。」）就一句一句剪掉結尾、留下前面的答案；
    整段都是預告＝""。不是預告＝原樣。"""
    from synox.agent.claims import progress_only
    text = (text or "").strip()
    while text and progress_only(text):
        body = text.rstrip(_SENTENCE_END + " ")
        cut = max(body.rfind(ch) for ch in _SENTENCE_END)
        if cut < 0:
            return ""                               # 沒有前一句：整段都是預告
        text = body[:cut + 1].strip()
    return text


def worth_keeping(earlier: Iterable[str], current: str = "") -> List[str]:
    """要送的那幾段（照順序、去頭尾空白）：前幾步的**只留最後一段**；那一段結尾的預告句（claims.progress_only）剪掉，
    剪完還有 MIN_EARLIER 字以上才放（整段都是預告、或剪完太短＝不放）；＋這一步的（有字就算）。還沒過閘門。
    強模型每一步都會寫一段旁白：全部疊在答案前面會太長，所以前幾步最多一段。"""
    out: List[str] = []
    for text in reversed([t.strip() for t in earlier or () if (t or "").strip()]):
        text = drop_trailing_promise(text)
        if len(text) >= MIN_EARLIER:
            out.append(text)
            break
    if (current or "").strip():
        out.append(current.strip())
    return out


def merge(texts: Iterable[str], final: str = "") -> str:
    """收著的幾段＋最後那則 → 一則（空行隔開）。已經包含在最後那則裡的、重複的不放。都沒有＝final 原樣。"""
    final = final or ""
    kept: List[str] = []
    for text in texts or ():
        text = (text or "").strip()
        if not text or text in final or text in kept:
            continue
        kept.append(text)
    if not kept:
        return final
    return "\n\n".join(kept + ([final] if final.strip() else []))


__all__ = ["MIN_EARLIER", "merge", "worth_keeping"]
