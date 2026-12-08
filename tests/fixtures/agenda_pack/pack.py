"""測試用（docs/adr/0061）：pack.json 宣告的排程與事件觸發。每個指令都把自己被叫的事記在 app.extras["agendademo_calls"]。"""


def install(app, pack):
    g = pack.group
    calls = app.extras.setdefault("agendademo_calls", [])

    def summary(api, chat_id, user, args):
        calls.append(("summary", list(args)))
        api.send_message(chat_id, "📰 摘要：" + " ".join(args))

    def tidy(api, chat_id, user, args):
        calls.append(("tidy", list(args)))
        api.send_message(chat_id, "🧹 整理好了")

    def wipe(api, chat_id, user, args):
        calls.append(("wipe", list(args)))
        api.send_message(chat_id, "清掉了")

    def nuke(api, chat_id, user, args):
        calls.append(("nuke", list(args)))

    def checkin(api, chat_id, user, args):
        calls.append(("checkin", list(args)))
        pack.report_status("ok", "打卡了", tag="checked-in")
        api.send_message(chat_id, "✅ 打卡了")

    g.leaf("summary", summary, "摘要", effect="read")
    g.leaf("tidy", tidy, "整理", effect="write")
    g.leaf("wipe", wipe, "清除（要解鎖）", effect="write")
    g.leaf("nuke", nuke, "危險的", effect="danger")
    g.leaf("checkin", checkin, "打卡", effect="write")
