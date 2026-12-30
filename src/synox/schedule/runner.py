"""
排程器：掃 data/schedule.json(.enc)（伺服器版：每個人的 data/users/<id>/schedule.json.enc），到點就做。

- 什麼時候看：**睡到下一件事的時間**（next_wake：最早的到點、延後到的時間、每天型的下一次、/schedule_* 的下一個時刻），
  最多 CHECK_INTERVAL 秒一定再看一次（別的程式改了檔、電腦睡醒、時鐘被調）。清單一有寫入（新增、延後、改時間）就馬上重看
  （ScheduleStore.add_listener → runtime 的 poke）。所以到點的提醒在那一秒附近就送出，平常也不用一直讀檔。

- remind（/remind_*）：交給提醒引擎（engine.py，docs/adr/0029 §3.1）——到點判斷、晚了照響、錯過怎麼說、
  送達確認與「沒送到不刪」都在那裡；送出走送達層（notify/delivery.py；還沒接上時退回通知中心的舊送法）。
- command（/schedule_add）：以排程擁有者的身分造一則 Inbound 交給 dispatcher，via=ROUTINE——
  走的是跟打字一模一樣的指令路由與 authorize()（SDK invariant 1；建立時已經用 via=SCHEDULE 驗過）。
  一天只跑一次（last_run＝今天就跳過）；一次性的跑完就刪掉。這一輪不換資料格式。
  晚了 LATE_MAX_MIN 分鐘以內照跑（補跑）；**晚更多（電腦睡著、SYNOX 沒開）不自動跑，但明說一次**（docs/adr/0065 §3）：
  「排程 08:00 /x 沒有跑到…要現在做就傳 /x」，然後記成今天處理過（每天的）／從清單拿掉（一次性的）。
  以前是什麼都不說：每天的那次靜靜跳過，過了日期的一次性排程永遠留在清單裡、永遠不跑。
- 限定星期（days，docs/adr/0076）：不是那幾天＝那天不算到點、也不算錯過；下一次的時刻跳到下一個對的那天。
- 連續失敗自動暫停（docs/adr/0076）：跑不成（權限擋下、指令不存在、執行時出錯）算一次失敗，成功就歸零；
  連續 days.PAUSE_AFTER 次就暫停（不再到點跑、不算錯過），通知擁有者一次（附〔▶ 恢復〕按鈕＝/schedule_resume，
  按鈕綁 schedule.resume 節點：dispatcher 先用按的人 authorize）。暫停中的一筆在清單與網頁總表看得到。
- 提醒引擎連續失敗 ENGINE_ALERT_AFTER 次：直接通知「提醒引擎停了」（恢復時再說一聲）。
- 只在 App.run()（Start.bat）時啟動；終端機模式不跑排程（不然提醒會插在你打字的中間）。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, List, Optional, Tuple

from isdtelekit.core.channel import ROUTINE_CHANNEL, Inbound
from isdtelekit.core.registry import ROUTINE

from synox.schedule import days as days_mod
from synox.schedule.store import ScheduleStore

CHECK_INTERVAL = 10            # 最多幾秒一定看一次（平常睡到 next_wake；見上面）
LATE_MAX_MIN = 60
ENGINE_ALERT_AFTER = 3          # 提醒引擎連續失敗幾次就直接通知
MAX_BACKOFF = 60.0              # runtime 任務的失敗退避上限（秒）：提醒不能等 30 分鐘

T_ENGINE_DOWN = ("⚠️ 提醒引擎停了：連續 {n} 次檢查都失敗，到點的提醒可能不會響。"
                 "SYNOX 每分鐘會再試一次；一直這樣的話，到網頁主控面板看「提醒與排程」的日誌，或重開 SYNOX。")
T_ENGINE_BACK = "✅ 提醒引擎恢復了：剛剛沒響到的，會照補送的規則補上。"
T_PAUSED = ("⏸ 排程「{when} {command}」連續 {n} 次跑不成（{why}），先自動暫停了：不會再到點跑。\n"
            "要恢復：按下面的〔▶ 恢復〕，或打 /schedule_resume {pos}；不要了：/schedule_rm {pos}")
RESUME_PREFIX = "sched_resume:"
T_MISSED = ("⏰ 排程「{when} {command}」沒有跑到：那時候 SYNOX 沒在跑或電腦睡著了"
            "（晚超過 {late} 分鐘就不自動補跑，免得在不對的時間做）。\n要現在做的話，直接傳：{command}")


class EngineDown(RuntimeError):
    pass


class ScheduleRunner:

    def __init__(self, app, store: ScheduleStore, clock: Callable[[], datetime] = datetime.now):
        from synox.schedule.engine import ReminderEngine, app_deliver, app_resolve
        self.app = app
        self.store = store
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()        # 沒有 runtime 的舊組法：清單變了叫醒自己的執行緒
        self._thread: Optional[threading.Thread] = None
        config = getattr(app, "extras", {}).get("synox_config") or getattr(app, "config", None)
        self.engine = ReminderEngine(store, lambda msg: app_deliver(app, msg),
                                     resolve=lambda uid, key, **kw: app_resolve(app, uid, key, **kw),
                                     owner_default=getattr(app, "owner_id", None),
                                     status_dir=getattr(config, "data_dir", None), who="app")
        self.engine_failures = 0
        self.engine_alerted = False
        self.skipped_for_sentinel = 0         # 哨兵還拿著引擎鎖、這一輪沒跑的次數（給測試、log）

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="ScheduleRunner")
        self._thread.start()
        logging.info("[SCHEDULE] runner started (every %ss)", CHECK_INTERVAL)

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        """清單變了（沒有 runtime 的舊組法用；有 runtime 時是 loop.poke）。"""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.tick()
            except Exception:
                logging.exception("[SCHEDULE] tick failed")
            self._wake.wait(self.sleep_for())

    def sleep_for(self, now: Optional[float] = None) -> float:
        """這一輪做完要睡幾秒：到 next_wake，最多 CHECK_INTERVAL、最少 0.02。"""
        now = time.time() if now is None else now
        at = self.next_wake_ts()
        if at is None:
            return float(CHECK_INTERVAL)
        return max(0.02, min(float(CHECK_INTERVAL), at - now))

    # ── 下一件事幾點 ──────────────────────────────────────────────────

    def next_wake(self, now: Optional[datetime] = None) -> Optional[datetime]:
        """提醒引擎的下一件事（engine.next_wake）與 /schedule_* 的下一個時刻，取早的；都沒有＝None。
        哨兵在跑提醒引擎時（主程式這一輪不跑）不算提醒的，只算指令的。"""
        now = now or self._clock()
        best = None
        try:
            from synox.notify import delivery
            if delivery.is_engine(self.app):
                best = self.engine.next_wake(now)
        except Exception:
            logging.exception("[SCHEDULE] cannot work out the next reminder time")
        for at in self._command_times(now):
            if best is None or at < best:
                best = at
        return best

    def next_wake_ts(self, now: Optional[datetime] = None) -> Optional[float]:
        at = self.next_wake(now)
        if at is None:
            return None
        from synox.schedule import reminder as R
        return R.aware(at).timestamp()

    def _command_times(self, now: datetime) -> List[datetime]:
        """每個 /schedule_* 指令下一次的時刻（> now；同 _late_min 的規則：今天做過的、不是今天的一次性的看明天／那天）。"""
        from synox.schedule import reminder as R
        now_aware = R.aware(now)
        naive = now_aware.astimezone(R.local_tz()).replace(tzinfo=None)
        out = []
        try:
            stores = self.store.all_stores()
        except Exception:
            return out
        for store in stores:
            try:
                items = store.items("command")
            except Exception:
                continue
            for it in items:
                if days_mod.is_paused(it):
                    continue
                slot = self._slot(it, naive)
                if slot is None:
                    continue
                if not it.get("date") and (slot <= naive or
                                           it.get("last_run") == slot.strftime("%Y-%m-%d")):
                    slot = slot + timedelta(days=1)
                if not it.get("date"):
                    for _ in range(7):                       # 限定星期：找下一個對的那天
                        if days_mod.runs_on(it, slot.weekday()):
                            break
                        slot = slot + timedelta(days=1)
                at = R.aware(slot)
                if at > now_aware:
                    out.append(at)
        return out

    # ── /schedule_*（指令）的到點判斷：格式不變 ──────────────────────────────

    @staticmethod
    def _slot(it: dict, now: datetime) -> Optional[datetime]:
        """這個項目「今天該響的那一次」（一次性的：那一天那一刻；每天的：今天那一刻）。格式壞掉＝None。"""
        try:
            h, m = (int(x) for x in str(it.get("time", "")).split(":"))
            day = datetime.strptime(it["date"], "%Y-%m-%d") if it.get("date") else now
            return day.replace(hour=h, minute=m, second=0, microsecond=0)
        except (ValueError, TypeError):
            return None

    def _late_min(self, it: dict, now: datetime) -> Optional[int]:
        """到點了嗎：None＝還沒／不是今天／今天做過／暫停中／今天不是它的星期；0＝準時（同一分鐘）；
        >0＝晚了幾分鐘（建立之後才到的那一次）。"""
        today = now.strftime("%Y-%m-%d")
        if it.get("last_run") == today or (it.get("date") and it.get("date") != today):
            return None
        if days_mod.is_paused(it) or (not it.get("date") and not days_mod.runs_on(it, now.weekday())):
            return None
        if it.get("time") == now.strftime("%H:%M"):
            return 0
        slot = self._slot(it, now)
        if slot is None or slot > now:
            return None
        if float(it.get("created") or 0) > slot.timestamp():          # 08:10 才設的「每天 08:00」：明天才算
            return None
        return max(1, int((now - slot).total_seconds() // 60))

    def due_pairs(self, now: Optional[datetime] = None) -> List[Tuple[ScheduleStore, dict]]:
        """到點的排程指令 (那個人的 store, 項目)，包括晚了 LATE_MAX_MIN 分鐘以內的。"""
        now = now or self._clock()
        out = []
        for store in self.store.all_stores():
            for it in store.items("command"):
                late = self._late_min(it, now)
                if late is not None and late <= LATE_MAX_MIN:
                    out.append((store, it))
        return out

    def missed_pairs(self, now: Optional[datetime] = None) -> List[Tuple[ScheduleStore, dict]]:
        """錯過、而且晚太久不自動補跑的排程指令：今天那一次晚了超過 LATE_MAX_MIN 分鐘（還沒處理過）、
        或一次性的日期已經過了。建立之後才到的那一次才算（建立前就過了的不算錯過）。"""
        now = now or self._clock()
        today = now.strftime("%Y-%m-%d")
        out = []
        for store in self.store.all_stores():
            for it in store.items("command"):
                if days_mod.is_paused(it):
                    continue
                date = it.get("date") or ""
                if date and date < today:
                    slot = self._slot(it, now)
                    if slot is not None and float(it.get("created") or 0) <= slot.timestamp():
                        out.append((store, it))
                    continue
                late = self._late_min(it, now)
                if late is not None and late > LATE_MAX_MIN:
                    out.append((store, it))
        return out

    def due(self, now: Optional[datetime] = None) -> List[dict]:
        return [it for _store, it in self.due_pairs(now)]

    # ── 一輪 ─────────────────────────────────────────────────────────

    def tick(self, now: Optional[datetime] = None) -> List[dict]:
        """做完到點的那些，回傳做了哪幾個（響了的提醒＋跑了的指令；測試用）。
        提醒引擎有清單讀不了＝丟 EngineDown（runtime 算一次失敗；連續失敗會通知）。"""
        now = now or self._clock()
        fired = self._tick_engine(now)
        today = now.strftime("%Y-%m-%d")
        for store, item in self.due_pairs(now):
            try:
                why = self._fire(item, store.tg_id)
            except Exception as e:
                logging.exception("[SCHEDULE] item %s failed", item.get("id"))
                why = f"執行時出錯：{type(e).__name__}"
            if item.get("date"):
                store.remove_id(item["id"])
            else:
                store.mark_run(item["id"], today)
                self._outcome(store, item, why)
            fired.append(item)
        for store, item in self.missed_pairs(now):
            self._missed(item, store.tg_id, now)
            if item.get("date"):
                store.remove_id(item["id"])
            else:
                store.mark_run(item["id"], today)
        if self.engine.failed_stores:
            raise EngineDown(f"提醒引擎有 {self.engine.failed_stores} 份清單讀不了")
        return fired

    def _tick_engine(self, now: datetime) -> List[dict]:
        from synox.notify import delivery
        if not delivery.is_engine(self.app):           # 提醒哨兵還在跑（還沒讓位）：它在送，這一輪不跑，不會重複
            self.skipped_for_sentinel += 1
            self.engine.failed_stores = 0
            if self.skipped_for_sentinel == 1:
                logging.info("[SCHEDULE] reminder sentinel still runs the reminder engine; skipping this round")
            return []
        self.skipped_for_sentinel = 0
        try:
            fired = self.engine.tick(now)
            broken = bool(self.engine.failed_stores)
        except Exception:
            logging.exception("[SCHEDULE] reminder engine failed")
            fired, broken = [], True
            self.engine.failed_stores = max(1, self.engine.failed_stores)
        if broken:
            self.engine_failures += 1
            if self.engine_failures >= ENGINE_ALERT_AFTER and not self.engine_alerted:
                self.engine_alerted = True
                self._alert(T_ENGINE_DOWN.format(n=self.engine_failures))
        else:
            if self.engine_alerted:
                self._alert(T_ENGINE_BACK)
            self.engine_failures = 0
            self.engine_alerted = False
        return fired

    def _alert(self, text: str) -> None:
        try:
            from synox import notify
            notify.owner(self.app, text, kind="safety", level="warn")
        except Exception:
            logging.exception("[SCHEDULE] cannot tell the owner the reminder engine is down")

    def _owner_of(self, item: dict, store_owner: Optional[int]) -> int:
        return int(store_owner if store_owner is not None else (item.get("owner") or self.app.owner_id))

    def _missed(self, item: dict, store_owner: Optional[int], now: datetime) -> None:
        owner = self._owner_of(item, store_owner)
        when = (f"{item.get('date')} " if item.get("date") else "") + str(item.get("time") or "")
        logging.info("[SCHEDULE] command %s missed (too late to catch up) → %s", item.get("id"), owner)
        try:
            self.app.notify(owner, T_MISSED.format(when=when, command=item.get("command", ""), late=LATE_MAX_MIN))
        except Exception:
            logging.exception("[SCHEDULE] cannot tell %s about a missed command", owner)

    def _outcome(self, store: ScheduleStore, item: dict, why: Optional[str]) -> None:
        """每天的那一筆跑完：記成功／失敗；剛好連續失敗到上限就暫停並通知（附〔▶ 恢復〕按鈕）。不往外丟。"""
        try:
            paused = store.record_outcome(item["id"], why is not None, days_mod.PAUSE_AFTER, why or "",
                                          now=self._clock().timestamp())
        except Exception:
            logging.exception("[SCHEDULE] cannot record the outcome of %s", item.get("id"))
            return
        if paused is None:
            return
        owner = self._owner_of(paused, store.tg_id)
        pos = next((i for i, it in enumerate(store.items("command"), 1) if it.get("id") == paused.get("id")), 0)
        logging.warning("[SCHEDULE] command %s paused after %s failures", paused.get("id"), paused.get("fails"))
        text = T_PAUSED.format(when=days_mod.when_text(paused), command=paused.get("command", ""),
                               n=paused.get("fails"), why=paused.get("paused") or "", pos=pos)
        markup = {"inline_keyboard": [[{"text": "▶ 恢復", "callback_data": f"{RESUME_PREFIX}{paused.get('id')}"}]]}
        try:
            self.app.notify(owner, text, markup)
        except TypeError:                                 # 舊的組法沒有 markup 參數：只送字
            self.app.notify(owner, text)
        except Exception:
            logging.exception("[SCHEDULE] cannot tell %s a schedule was paused", owner)

    def _fire(self, item: dict, store_owner: Optional[int] = None) -> Optional[str]:
        """以排程擁有者的身分跑那個指令。回 None＝跑了；字串＝沒跑成的原因（算一次失敗）。
        執行中丟出的例外照樣往外丟（tick 記成失敗）。"""
        # 伺服器版：每人一份的檔案是誰的就以誰的身分跑（不信檔案裡寫的 owner）
        owner = self._owner_of(item, store_owner)
        command = item.get("command", "")
        logging.info("[SCHEDULE] command %s → %s: %s", item.get("id"), owner, command)
        inbound = Inbound(ROUTINE_CHANNEL, user_id=owner, chat_id=owner, text=command, username="schedule",
                          sent_at=time.time())
        from synox.guard.origin import Origin, using
        with using(Origin("schedule", owner, surface="schedule")):          # 排程到點（ADR 0025 §2）
            route = self.app.dispatcher.handle(self.app.home, inbound, via=ROUTINE)
        if getattr(route, "kind", "") in ("denied", "unknown_command"):
            why = route.reason or route.kind
            self.app.notify(owner, f"⏸ 排程 {item.get('time')} {command} 沒有跑成（{why}）。"
                                   "\n/schedule_list 看、/schedule_rm 刪。")
            return str(why)
        return None
