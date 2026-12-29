"""
隱私瀏覽模式給人看的字（ADR 0078），12 種語言（跟安裝精靈 `synox.wizard.i18n.LANGS` 同一份清單、同一個 lang.txt）。

    from synox.privacy import texts
    texts.t("on", lang="en", idle=30, ai=texts.t("ai_local", lang="en"))

- zh-TW 是原文；其他語言是模型翻的，NATIVE-SPEAKER REVIEW（要母語者校對）。少了哪個 key 先退回 en，再退回 zh-TW。
- 語言：`lang_of()` 讀 SYNOX 資料夾的 lang.txt（安裝時選的）；沒有＝zh-TW。
- 給 AI 看的字（工具結果的替身）不在這裡：AI 的提示一律 zh-TW（agent/prompt.py），放在 `privacy/agent.py`。
- 每個語言的 key 與 {佔位} 一樣：tests/test_privacy_mode.py 檢查。
"""

from __future__ import annotations

import os
from typing import Optional

DEFAULT = "zh-TW"

TEXTS = {
    "zh-TW": {
        "on": "🕶 隱私瀏覽開了。\n這一段之後的對話不存：對話紀錄、AI 記憶、工作紀錄、延後重跑、備份都沒有它；"
              "/private off、閒置 {idle} 分鐘或關掉網頁就從記憶體清掉。\n⚠️ AI 仍然看得到你在這段打的字。{ai}\n"
              "私人工具（例如看日記）的內容只給你看，不給 AI。",
        "ai_sees": "⚠️ AI 仍然看得到你在這段打的字。",
        "ai_remote": "你的 AI 是遠端服務：你打的字會送到那家服務，照它的規則保存。",
        "ai_local": "你的 AI 在這台電腦或你自己的網路上。",
        "ai_none": "現在沒有設定 AI，只能用指令。",
        "already": "🕶 這一段已經在隱私瀏覽中。結束：/private off",
        "off": "🕶 隱私瀏覽結束了，這一段的內容已經清掉。",
        "not_on": "這一段沒有開隱私瀏覽。要開：/private on",
        "status_on": "🕶 隱私瀏覽中（開了 {mins} 分鐘；再 {left} 分鐘沒動靜會自動結束）。結束：/private off",
        "where": "🕶 隱私瀏覽只能在這台電腦的網頁或終端機開：Telegram、Discord、手機入口會在它們那邊留下訊息。",
        "owner": "🕶 隱私瀏覽只有擁有者本人能開。",
        "chat": "🕶 這一段不能開隱私瀏覽（工具頁、常駐助理、群組都不行）。按「新對話」再開。",
        "usage": "用法：/private on（開）、/private off（結束）、/private（看狀態）",
        "need": "🕶 這個指令會顯示私人內容，只在隱私瀏覽模式下能用：在這台電腦的網頁或終端機打 /private on，再叫一次。",
        "ended_idle": "🕶 隱私瀏覽閒置太久，已經結束，內容清掉了。",
        "ended_max": "🕶 隱私瀏覽開滿 {hours} 小時，已經結束，內容清掉了。",
        "ended_gone": "🕶 隱私瀏覽結束了（網頁關掉或換到別段對話），內容清掉了。",
        "ended_logout": "🕶 登出了，隱私瀏覽一起結束，內容清掉了。",
        "ended_stopped": "🕶 SYNOX 停了，隱私瀏覽結束，內容清掉了。",
        "banner_title": "🕶 隱私瀏覽中",
        "banner_saved": "不存：對話紀錄、AI 記憶、工作紀錄、延後重跑、備份。按「結束」、閒置 {idle} 分鐘、關掉網頁或換到別段對話 2 分鐘就清掉。",
        "banner_kept": "還會留：安全紀錄（沒有內容）、AI 用量（只有次數與 token 數）。",
        "button_end": "結束隱私瀏覽",
        "button_start": "🕶 隱私瀏覽",
        "button_start_title": "開隱私瀏覽：這一段之後的對話不存（AI 仍然看得到你打的字）",
        "other_login": "這段在隱私瀏覽中：只有開它的那個瀏覽器能看、能打字。",
        "no_media": "〔隱私瀏覽中不存圖片和檔案，這個沒有顯示〕",
    },
    "zh-CN": {
        "on": "🕶 隐私浏览已开启。\n这一段之后的对话不保存：对话记录、AI 记忆、工作记录、延后重跑、备份都没有它；"
              "/private off、闲置 {idle} 分钟或关闭网页就从内存清掉。\n⚠️ AI 仍然看得到你在这段输入的字。{ai}\n"
              "私人工具（例如看日记）的内容只给你看，不给 AI。",
        "ai_sees": "⚠️ AI 仍然看得到你在这段输入的字。",
        "ai_remote": "你的 AI 是远程服务：你输入的字会送到那家服务，按它的规则保存。",
        "ai_local": "你的 AI 在这台电脑或你自己的网络上。",
        "ai_none": "现在没有设置 AI，只能用指令。",
        "already": "🕶 这一段已经在隐私浏览中。结束：/private off",
        "off": "🕶 隐私浏览结束了，这一段的内容已经清掉。",
        "not_on": "这一段没有开启隐私浏览。要开启：/private on",
        "status_on": "🕶 隐私浏览中（开了 {mins} 分钟；再 {left} 分钟没有动静会自动结束）。结束：/private off",
        "where": "🕶 隐私浏览只能在这台电脑的网页或终端机开启：Telegram、Discord、手机入口会在它们那边留下消息。",
        "owner": "🕶 隐私浏览只有拥有者本人能开启。",
        "chat": "🕶 这一段不能开启隐私浏览（工具页、常驻助理、群组都不行）。按「新对话」再开启。",
        "usage": "用法：/private on（开启）、/private off（结束）、/private（看状态）",
        "need": "🕶 这个指令会显示私人内容，只在隐私浏览模式下能用：在这台电脑的网页或终端机输入 /private on，再调用一次。",
        "ended_idle": "🕶 隐私浏览闲置太久，已经结束，内容清掉了。",
        "ended_max": "🕶 隐私浏览开满 {hours} 小时，已经结束，内容清掉了。",
        "ended_gone": "🕶 隐私浏览结束了（网页关闭或换到别的对话），内容清掉了。",
        "ended_logout": "🕶 已登出，隐私浏览一起结束，内容清掉了。",
        "ended_stopped": "🕶 SYNOX 停了，隐私浏览结束，内容清掉了。",
        "banner_title": "🕶 隐私浏览中",
        "banner_saved": "不保存：对话记录、AI 记忆、工作记录、延后重跑、备份。按「结束」、闲置 {idle} 分钟、关闭网页或换到别的对话 2 分钟就清掉。",
        "banner_kept": "还会保留：安全记录（没有内容）、AI 用量（只有次数与 token 数）。",
        "button_end": "结束隐私浏览",
        "button_start": "🕶 隐私浏览",
        "button_start_title": "开启隐私浏览：这一段之后的对话不保存（AI 仍然看得到你输入的字）",
        "other_login": "这段在隐私浏览中：只有开启它的那个浏览器能看、能输入。",
        "no_media": "〔隐私浏览中不保存图片和文件，这个没有显示〕",
    },
    "en": {
        "on": "🕶 Private browsing is on.\nFrom now on this chat is not saved: not in the chat history, AI memory, "
              "job logs, retry queue or backups. /private off, {idle} idle minutes or closing the page clears it "
              "from memory.\n⚠️ The AI still sees what you type here. {ai}\n"
              "Private tools (for example reading your diary) show their content to you only, never to the AI.",
        "ai_sees": "⚠️ The AI still sees what you type here.",
        "ai_remote": "Your AI is a remote service: what you type is sent there and kept under its rules.",
        "ai_local": "Your AI runs on this computer or on your own network.",
        "ai_none": "No AI is set up right now; only commands work.",
        "already": "🕶 This chat is already in private browsing. To end it: /private off",
        "off": "🕶 Private browsing has ended and this chat's content has been cleared.",
        "not_on": "Private browsing is not on in this chat. To turn it on: /private on",
        "status_on": "🕶 Private browsing (on for {mins} min; ends by itself after {left} more min without activity). To end: /private off",
        "where": "🕶 Private browsing can only be turned on in the web page or terminal on this computer: Telegram, Discord and the phone entrance keep messages on their side.",
        "owner": "🕶 Only the owner can turn on private browsing.",
        "chat": "🕶 Private browsing is not available in this chat (not in the tools chat, the resident assistant or groups). Start a new chat first.",
        "usage": "Usage: /private on (start), /private off (end), /private (status)",
        "need": "🕶 This command shows private content and only works in private browsing: type /private on in the web page or terminal on this computer, then try again.",
        "ended_idle": "🕶 Private browsing was idle too long and has ended; its content has been cleared.",
        "ended_max": "🕶 Private browsing reached {hours} hours and has ended; its content has been cleared.",
        "ended_gone": "🕶 Private browsing has ended (the page was closed or you switched chats); its content has been cleared.",
        "ended_logout": "🕶 You logged out, so private browsing has ended and its content has been cleared.",
        "ended_stopped": "🕶 SYNOX stopped, so private browsing has ended and its content has been cleared.",
        "banner_title": "🕶 Private browsing",
        "banner_saved": "Not saved: chat history, AI memory, job logs, retry queue, backups. Cleared when you press End, after {idle} idle minutes, or 2 minutes after closing the page or switching chats.",
        "banner_kept": "Still kept: the security log (no content) and AI usage (counts and tokens only).",
        "button_end": "End private browsing",
        "button_start": "🕶 Private",
        "button_start_title": "Start private browsing: this chat is not saved from now on (the AI still sees what you type)",
        "other_login": "This chat is in private browsing: only the browser that started it can read or type here.",
        "no_media": "[Images and files are not kept in private browsing; this one is not shown]",
    },
    "es": {
        "on": "🕶 Navegación privada activada.\nDesde ahora este chat no se guarda: ni en el historial, ni en la memoria de la IA, "
              "ni en los registros de trabajos, la cola de reintentos o las copias de seguridad. /private off, {idle} minutos "
              "sin actividad o cerrar la página lo borra de la memoria.\n⚠️ La IA sigue viendo lo que escribes aquí. {ai}\n"
              "Las herramientas privadas (por ejemplo, leer tu diario) te muestran el contenido solo a ti, nunca a la IA.",
        "ai_sees": "⚠️ La IA sigue viendo lo que escribes aquí.",
        "ai_remote": "Tu IA es un servicio remoto: lo que escribes se envía allí y se guarda según sus reglas.",
        "ai_local": "Tu IA funciona en este ordenador o en tu propia red.",
        "ai_none": "Ahora no hay IA configurada; solo funcionan los comandos.",
        "already": "🕶 Este chat ya está en navegación privada. Para terminar: /private off",
        "off": "🕶 La navegación privada terminó y el contenido de este chat se borró.",
        "not_on": "La navegación privada no está activada en este chat. Para activarla: /private on",
        "status_on": "🕶 Navegación privada (activa desde hace {mins} min; termina sola tras {left} min más sin actividad). Para terminar: /private off",
        "where": "🕶 La navegación privada solo se puede activar en la página web o la terminal de este ordenador: Telegram, Discord y la entrada del móvil guardan mensajes de su lado.",
        "owner": "🕶 Solo el propietario puede activar la navegación privada.",
        "chat": "🕶 La navegación privada no está disponible en este chat (ni en el de herramientas, ni con el asistente residente, ni en grupos). Abre un chat nuevo primero.",
        "usage": "Uso: /private on (activar), /private off (terminar), /private (estado)",
        "need": "🕶 Este comando muestra contenido privado y solo funciona en navegación privada: escribe /private on en la página web o la terminal de este ordenador y vuelve a intentarlo.",
        "ended_idle": "🕶 La navegación privada estuvo inactiva demasiado tiempo y terminó; su contenido se borró.",
        "ended_max": "🕶 La navegación privada llegó a {hours} horas y terminó; su contenido se borró.",
        "ended_gone": "🕶 La navegación privada terminó (se cerró la página o cambiaste de chat); su contenido se borró.",
        "ended_logout": "🕶 Cerraste la sesión, así que la navegación privada terminó y su contenido se borró.",
        "ended_stopped": "🕶 SYNOX se detuvo, así que la navegación privada terminó y su contenido se borró.",
        "banner_title": "🕶 Navegación privada",
        "banner_saved": "No se guarda: historial, memoria de la IA, registros de trabajos, cola de reintentos, copias de seguridad. Se borra al pulsar Terminar, tras {idle} minutos sin actividad o 2 minutos después de cerrar la página o cambiar de chat.",
        "banner_kept": "Se sigue guardando: el registro de seguridad (sin contenido) y el uso de la IA (solo cantidades y tokens).",
        "button_end": "Terminar navegación privada",
        "button_start": "🕶 Privado",
        "button_start_title": "Iniciar navegación privada: desde ahora este chat no se guarda (la IA sigue viendo lo que escribes)",
        "other_login": "Este chat está en navegación privada: solo el navegador que la inició puede leer o escribir aquí.",
        "no_media": "[En navegación privada no se guardan imágenes ni archivos; este no se muestra]",
    },
    "fr": {
        "on": "🕶 Navigation privée activée.\nÀ partir de maintenant, cette discussion n'est pas enregistrée : ni dans l'historique, "
              "ni dans la mémoire de l'IA, ni dans les journaux de tâches, la file de relance ou les sauvegardes. /private off, "
              "{idle} minutes d'inactivité ou la fermeture de la page l'effacent de la mémoire.\n⚠️ L'IA voit toujours ce que "
              "vous tapez ici. {ai}\nLes outils privés (par exemple lire votre journal) ne montrent leur contenu qu'à vous, "
              "jamais à l'IA.",
        "ai_sees": "⚠️ L'IA voit toujours ce que vous tapez ici.",
        "ai_remote": "Votre IA est un service distant : ce que vous tapez y est envoyé et conservé selon ses règles.",
        "ai_local": "Votre IA fonctionne sur cet ordinateur ou sur votre propre réseau.",
        "ai_none": "Aucune IA n'est configurée pour l'instant ; seules les commandes fonctionnent.",
        "already": "🕶 Cette discussion est déjà en navigation privée. Pour terminer : /private off",
        "off": "🕶 La navigation privée est terminée et le contenu de cette discussion a été effacé.",
        "not_on": "La navigation privée n'est pas activée dans cette discussion. Pour l'activer : /private on",
        "status_on": "🕶 Navigation privée (active depuis {mins} min ; se termine seule après {left} min de plus sans activité). Pour terminer : /private off",
        "where": "🕶 La navigation privée ne s'active que dans la page web ou le terminal de cet ordinateur : Telegram, Discord et l'entrée mobile gardent les messages de leur côté.",
        "owner": "🕶 Seul le propriétaire peut activer la navigation privée.",
        "chat": "🕶 La navigation privée n'est pas disponible ici (ni dans la discussion des outils, ni avec l'assistant résident, ni dans un groupe). Ouvrez d'abord une nouvelle discussion.",
        "usage": "Utilisation : /private on (activer), /private off (terminer), /private (état)",
        "need": "🕶 Cette commande affiche du contenu privé et ne fonctionne qu'en navigation privée : tapez /private on dans la page web ou le terminal de cet ordinateur, puis réessayez.",
        "ended_idle": "🕶 La navigation privée est restée inactive trop longtemps et s'est terminée ; son contenu a été effacé.",
        "ended_max": "🕶 La navigation privée a atteint {hours} heures et s'est terminée ; son contenu a été effacé.",
        "ended_gone": "🕶 La navigation privée s'est terminée (page fermée ou changement de discussion) ; son contenu a été effacé.",
        "ended_logout": "🕶 Vous vous êtes déconnecté : la navigation privée est terminée et son contenu a été effacé.",
        "ended_stopped": "🕶 SYNOX s'est arrêté : la navigation privée est terminée et son contenu a été effacé.",
        "banner_title": "🕶 Navigation privée",
        "banner_saved": "Non enregistré : historique, mémoire de l'IA, journaux de tâches, file de relance, sauvegardes. Effacé quand vous appuyez sur Terminer, après {idle} minutes d'inactivité, ou 2 minutes après avoir fermé la page ou changé de discussion.",
        "banner_kept": "Toujours conservé : le journal de sécurité (sans contenu) et l'usage de l'IA (nombres et jetons seulement).",
        "button_end": "Terminer la navigation privée",
        "button_start": "🕶 Privé",
        "button_start_title": "Démarrer la navigation privée : cette discussion n'est plus enregistrée (l'IA voit toujours ce que vous tapez)",
        "other_login": "Cette discussion est en navigation privée : seul le navigateur qui l'a démarrée peut la lire ou y écrire.",
        "no_media": "[Les images et fichiers ne sont pas gardés en navigation privée ; celui-ci n'est pas affiché]",
    },
    "de": {
        "on": "🕶 Privates Surfen ist an.\nAb jetzt wird dieser Chat nicht gespeichert: nicht im Verlauf, im KI-Gedächtnis, "
              "in den Job-Protokollen, in der Wiederholungsliste oder in Backups. /private off, {idle} Minuten ohne Aktivität "
              "oder das Schließen der Seite löscht ihn aus dem Speicher.\n⚠️ Die KI sieht weiterhin, was du hier tippst. {ai}\n"
              "Private Werkzeuge (zum Beispiel dein Tagebuch lesen) zeigen ihren Inhalt nur dir, nie der KI.",
        "ai_sees": "⚠️ Die KI sieht weiterhin, was du hier tippst.",
        "ai_remote": "Deine KI ist ein entfernter Dienst: Was du tippst, wird dorthin geschickt und nach dessen Regeln gespeichert.",
        "ai_local": "Deine KI läuft auf diesem Computer oder in deinem eigenen Netzwerk.",
        "ai_none": "Gerade ist keine KI eingerichtet; nur Befehle funktionieren.",
        "already": "🕶 Dieser Chat ist schon im privaten Modus. Beenden: /private off",
        "off": "🕶 Privates Surfen ist beendet, der Inhalt dieses Chats wurde gelöscht.",
        "not_on": "Privates Surfen ist in diesem Chat nicht an. Einschalten: /private on",
        "status_on": "🕶 Privates Surfen (seit {mins} Min. an; endet von selbst nach {left} weiteren Min. ohne Aktivität). Beenden: /private off",
        "where": "🕶 Privates Surfen lässt sich nur in der Webseite oder im Terminal dieses Computers einschalten: Telegram, Discord und der Handy-Zugang speichern Nachrichten auf ihrer Seite.",
        "owner": "🕶 Nur der Besitzer kann privates Surfen einschalten.",
        "chat": "🕶 Privates Surfen geht in diesem Chat nicht (nicht im Werkzeug-Chat, beim residenten Assistenten oder in Gruppen). Starte zuerst einen neuen Chat.",
        "usage": "Verwendung: /private on (starten), /private off (beenden), /private (Status)",
        "need": "🕶 Dieser Befehl zeigt private Inhalte und funktioniert nur im privaten Modus: Tippe /private on in der Webseite oder im Terminal dieses Computers und versuche es erneut.",
        "ended_idle": "🕶 Privates Surfen war zu lange inaktiv und ist beendet; der Inhalt wurde gelöscht.",
        "ended_max": "🕶 Privates Surfen hat {hours} Stunden erreicht und ist beendet; der Inhalt wurde gelöscht.",
        "ended_gone": "🕶 Privates Surfen ist beendet (Seite geschlossen oder Chat gewechselt); der Inhalt wurde gelöscht.",
        "ended_logout": "🕶 Du hast dich abgemeldet, daher ist privates Surfen beendet und der Inhalt gelöscht.",
        "ended_stopped": "🕶 SYNOX wurde gestoppt, daher ist privates Surfen beendet und der Inhalt gelöscht.",
        "banner_title": "🕶 Privates Surfen",
        "banner_saved": "Nicht gespeichert: Verlauf, KI-Gedächtnis, Job-Protokolle, Wiederholungsliste, Backups. Gelöscht bei „Beenden“, nach {idle} Minuten ohne Aktivität oder 2 Minuten nach Schließen der Seite oder Chatwechsel.",
        "banner_kept": "Weiterhin gespeichert: das Sicherheitsprotokoll (ohne Inhalt) und die KI-Nutzung (nur Anzahl und Tokens).",
        "button_end": "Privates Surfen beenden",
        "button_start": "🕶 Privat",
        "button_start_title": "Privates Surfen starten: dieser Chat wird ab jetzt nicht gespeichert (die KI sieht weiterhin, was du tippst)",
        "other_login": "Dieser Chat ist im privaten Modus: Nur der Browser, der ihn gestartet hat, kann hier lesen oder tippen.",
        "no_media": "[Bilder und Dateien werden im privaten Modus nicht gespeichert; dies wird nicht angezeigt]",
    },
    "pt-BR": {
        "on": "🕶 Navegação privada ativada.\nA partir de agora esta conversa não é salva: nem no histórico, na memória da IA, "
              "nos registros de tarefas, na fila de nova tentativa ou nos backups. /private off, {idle} minutos sem atividade "
              "ou fechar a página apaga tudo da memória.\n⚠️ A IA ainda vê o que você digita aqui. {ai}\n"
              "Ferramentas privadas (por exemplo, ler seu diário) mostram o conteúdo só para você, nunca para a IA.",
        "ai_sees": "⚠️ A IA ainda vê o que você digita aqui.",
        "ai_remote": "Sua IA é um serviço remoto: o que você digita é enviado para lá e guardado conforme as regras dele.",
        "ai_local": "Sua IA roda neste computador ou na sua própria rede.",
        "ai_none": "Nenhuma IA está configurada agora; só os comandos funcionam.",
        "already": "🕶 Esta conversa já está em navegação privada. Para encerrar: /private off",
        "off": "🕶 A navegação privada terminou e o conteúdo desta conversa foi apagado.",
        "not_on": "A navegação privada não está ativada nesta conversa. Para ativar: /private on",
        "status_on": "🕶 Navegação privada (ativa há {mins} min; termina sozinha após mais {left} min sem atividade). Para encerrar: /private off",
        "where": "🕶 A navegação privada só pode ser ativada na página web ou no terminal deste computador: Telegram, Discord e a entrada pelo celular guardam mensagens do lado deles.",
        "owner": "🕶 Só o dono pode ativar a navegação privada.",
        "chat": "🕶 A navegação privada não está disponível nesta conversa (nem na de ferramentas, nem com o assistente residente, nem em grupos). Abra uma conversa nova primeiro.",
        "usage": "Uso: /private on (ativar), /private off (encerrar), /private (status)",
        "need": "🕶 Este comando mostra conteúdo privado e só funciona em navegação privada: digite /private on na página web ou no terminal deste computador e tente de novo.",
        "ended_idle": "🕶 A navegação privada ficou inativa por muito tempo e terminou; o conteúdo foi apagado.",
        "ended_max": "🕶 A navegação privada chegou a {hours} horas e terminou; o conteúdo foi apagado.",
        "ended_gone": "🕶 A navegação privada terminou (a página foi fechada ou você trocou de conversa); o conteúdo foi apagado.",
        "ended_logout": "🕶 Você saiu da conta, então a navegação privada terminou e o conteúdo foi apagado.",
        "ended_stopped": "🕶 O SYNOX parou, então a navegação privada terminou e o conteúdo foi apagado.",
        "banner_title": "🕶 Navegação privada",
        "banner_saved": "Não é salvo: histórico, memória da IA, registros de tarefas, fila de nova tentativa, backups. Apagado ao tocar em Encerrar, após {idle} minutos sem atividade ou 2 minutos depois de fechar a página ou trocar de conversa.",
        "banner_kept": "Ainda fica guardado: o registro de segurança (sem conteúdo) e o uso da IA (só contagens e tokens).",
        "button_end": "Encerrar navegação privada",
        "button_start": "🕶 Privado",
        "button_start_title": "Iniciar navegação privada: esta conversa deixa de ser salva (a IA ainda vê o que você digita)",
        "other_login": "Esta conversa está em navegação privada: só o navegador que a iniciou pode ler ou digitar aqui.",
        "no_media": "[Imagens e arquivos não são guardados na navegação privada; este não é exibido]",
    },
    "ru": {
        "on": "🕶 Приватный режим включён.\nС этого момента этот чат не сохраняется: ни в истории, ни в памяти ИИ, ни в журналах "
              "задач, очереди повторов или резервных копиях. /private off, {idle} минут бездействия или закрытие страницы "
              "стирают его из памяти.\n⚠️ ИИ по-прежнему видит то, что вы здесь пишете. {ai}\n"
              "Приватные инструменты (например, чтение дневника) показывают содержимое только вам, никогда ИИ.",
        "ai_sees": "⚠️ ИИ по-прежнему видит то, что вы здесь пишете.",
        "ai_remote": "Ваш ИИ — удалённый сервис: то, что вы пишете, отправляется туда и хранится по его правилам.",
        "ai_local": "Ваш ИИ работает на этом компьютере или в вашей собственной сети.",
        "ai_none": "Сейчас ИИ не настроен; работают только команды.",
        "already": "🕶 Этот чат уже в приватном режиме. Завершить: /private off",
        "off": "🕶 Приватный режим завершён, содержимое этого чата стёрто.",
        "not_on": "В этом чате приватный режим не включён. Включить: /private on",
        "status_on": "🕶 Приватный режим (включён {mins} мин; завершится сам через {left} мин без активности). Завершить: /private off",
        "where": "🕶 Приватный режим включается только на веб-странице или в терминале этого компьютера: Telegram, Discord и вход с телефона хранят сообщения у себя.",
        "owner": "🕶 Включить приватный режим может только владелец.",
        "chat": "🕶 В этом чате приватный режим недоступен (не в чате инструментов, не с постоянным помощником, не в группах). Сначала откройте новый чат.",
        "usage": "Использование: /private on (включить), /private off (завершить), /private (состояние)",
        "need": "🕶 Эта команда показывает личное содержимое и работает только в приватном режиме: введите /private on на веб-странице или в терминале этого компьютера и повторите.",
        "ended_idle": "🕶 Приватный режим слишком долго бездействовал и завершён; содержимое стёрто.",
        "ended_max": "🕶 Приватный режим проработал {hours} ч и завершён; содержимое стёрто.",
        "ended_gone": "🕶 Приватный режим завершён (страница закрыта или вы перешли в другой чат); содержимое стёрто.",
        "ended_logout": "🕶 Вы вышли из системы, поэтому приватный режим завершён и содержимое стёрто.",
        "ended_stopped": "🕶 SYNOX остановлен, поэтому приватный режим завершён и содержимое стёрто.",
        "banner_title": "🕶 Приватный режим",
        "banner_saved": "Не сохраняется: история, память ИИ, журналы задач, очередь повторов, резервные копии. Стирается по кнопке «Завершить», после {idle} минут бездействия или через 2 минуты после закрытия страницы или смены чата.",
        "banner_kept": "Сохраняется: журнал безопасности (без содержимого) и расход ИИ (только количество и токены).",
        "button_end": "Завершить приватный режим",
        "button_start": "🕶 Приватно",
        "button_start_title": "Включить приватный режим: этот чат больше не сохраняется (ИИ по-прежнему видит то, что вы пишете)",
        "other_login": "Этот чат в приватном режиме: читать и писать здесь может только браузер, который его включил.",
        "no_media": "[В приватном режиме изображения и файлы не сохраняются; это не показано]",
    },
    "ar": {
        "on": "🕶 تم تشغيل التصفح الخاص.\nمن الآن لا تُحفظ هذه المحادثة: لا في السجل ولا في ذاكرة الذكاء الاصطناعي ولا في سجلات "
              "المهام ولا في قائمة إعادة المحاولة ولا في النسخ الاحتياطية. ‎/private off‎ أو {idle} دقيقة من الخمول أو إغلاق "
              "الصفحة يمسحها من الذاكرة.\n⚠️ لا يزال الذكاء الاصطناعي يرى ما تكتبه هنا. {ai}\n"
              "الأدوات الخاصة (مثل قراءة يومياتك) تعرض محتواها لك وحدك، ولا تعطيه للذكاء الاصطناعي أبدًا.",
        "ai_sees": "⚠️ لا يزال الذكاء الاصطناعي يرى ما تكتبه هنا.",
        "ai_remote": "الذكاء الاصطناعي لديك خدمة بعيدة: ما تكتبه يُرسل إليها ويُحفظ وفق قواعدها.",
        "ai_local": "الذكاء الاصطناعي لديك يعمل على هذا الحاسوب أو على شبكتك الخاصة.",
        "ai_none": "لا يوجد ذكاء اصطناعي مُعدّ الآن؛ الأوامر فقط تعمل.",
        "already": "🕶 هذه المحادثة في التصفح الخاص بالفعل. للإنهاء: ‎/private off‎",
        "off": "🕶 انتهى التصفح الخاص ومُسح محتوى هذه المحادثة.",
        "not_on": "التصفح الخاص غير مُشغّل في هذه المحادثة. للتشغيل: ‎/private on‎",
        "status_on": "🕶 تصفح خاص (يعمل منذ {mins} دقيقة؛ ينتهي تلقائيًا بعد {left} دقيقة أخرى دون نشاط). للإنهاء: ‎/private off‎",
        "where": "🕶 لا يمكن تشغيل التصفح الخاص إلا من صفحة الويب أو الطرفية على هذا الحاسوب: تيليجرام وديسكورد ومدخل الهاتف تحتفظ بالرسائل لديها.",
        "owner": "🕶 المالك وحده يمكنه تشغيل التصفح الخاص.",
        "chat": "🕶 التصفح الخاص غير متاح في هذه المحادثة (ليس في محادثة الأدوات ولا مع المساعد المقيم ولا في المجموعات). ابدأ محادثة جديدة أولًا.",
        "usage": "الاستخدام: ‎/private on‎ (تشغيل)، ‎/private off‎ (إنهاء)، ‎/private‎ (الحالة)",
        "need": "🕶 هذا الأمر يعرض محتوى خاصًا ولا يعمل إلا في التصفح الخاص: اكتب ‎/private on‎ في صفحة الويب أو الطرفية على هذا الحاسوب ثم حاول مرة أخرى.",
        "ended_idle": "🕶 بقي التصفح الخاص خاملًا مدة طويلة وانتهى؛ مُسح محتواه.",
        "ended_max": "🕶 بلغ التصفح الخاص {hours} ساعات وانتهى؛ مُسح محتواه.",
        "ended_gone": "🕶 انتهى التصفح الخاص (أُغلقت الصفحة أو انتقلت إلى محادثة أخرى)؛ مُسح محتواه.",
        "ended_logout": "🕶 سجّلت الخروج، لذا انتهى التصفح الخاص ومُسح محتواه.",
        "ended_stopped": "🕶 توقف SYNOX، لذا انتهى التصفح الخاص ومُسح محتواه.",
        "banner_title": "🕶 تصفح خاص",
        "banner_saved": "لا يُحفظ: السجل، ذاكرة الذكاء الاصطناعي، سجلات المهام، قائمة إعادة المحاولة، النسخ الاحتياطية. يُمسح عند الضغط على «إنهاء»، أو بعد {idle} دقيقة من الخمول، أو بعد دقيقتين من إغلاق الصفحة أو تغيير المحادثة.",
        "banner_kept": "يبقى محفوظًا: سجل الأمان (بلا محتوى) واستخدام الذكاء الاصطناعي (الأعداد والرموز فقط).",
        "button_end": "إنهاء التصفح الخاص",
        "button_start": "🕶 خاص",
        "button_start_title": "بدء التصفح الخاص: لا تُحفظ هذه المحادثة من الآن (لا يزال الذكاء الاصطناعي يرى ما تكتبه)",
        "other_login": "هذه المحادثة في التصفح الخاص: المتصفح الذي بدأها وحده يمكنه القراءة أو الكتابة هنا.",
        "no_media": "[لا تُحفظ الصور والملفات في التصفح الخاص؛ لم يُعرض هذا]",
    },
    "hi": {
        "on": "🕶 निजी ब्राउज़िंग चालू है।\nअब से यह चैट सहेजी नहीं जाती: न इतिहास में, न AI की स्मृति में, न जॉब लॉग, "
              "दोबारा-कोशिश कतार या बैकअप में। /private off, {idle} मिनट निष्क्रियता या पेज बंद करने पर यह मेमोरी से मिट जाती है।\n"
              "⚠️ AI अब भी देखता है कि आप यहाँ क्या लिखते हैं। {ai}\n"
              "निजी टूल (जैसे आपकी डायरी पढ़ना) अपनी सामग्री सिर्फ़ आपको दिखाते हैं, AI को कभी नहीं।",
        "ai_sees": "⚠️ AI अब भी देखता है कि आप यहाँ क्या लिखते हैं।",
        "ai_remote": "आपका AI एक दूरस्थ सेवा है: आप जो लिखते हैं वह वहाँ भेजा जाता है और उसके नियमों के अनुसार रखा जाता है।",
        "ai_local": "आपका AI इसी कंप्यूटर या आपके अपने नेटवर्क पर चलता है।",
        "ai_none": "अभी कोई AI सेट नहीं है; सिर्फ़ कमांड काम करते हैं।",
        "already": "🕶 यह चैट पहले से निजी ब्राउज़िंग में है। बंद करें: /private off",
        "off": "🕶 निजी ब्राउज़िंग खत्म हो गई और इस चैट की सामग्री मिटा दी गई।",
        "not_on": "इस चैट में निजी ब्राउज़िंग चालू नहीं है। चालू करें: /private on",
        "status_on": "🕶 निजी ब्राउज़िंग ({mins} मिनट से चालू; {left} मिनट और बिना गतिविधि के अपने-आप खत्म होगी)। बंद करें: /private off",
        "where": "🕶 निजी ब्राउज़िंग सिर्फ़ इसी कंप्यूटर के वेब पेज या टर्मिनल में चालू हो सकती है: Telegram, Discord और फ़ोन एंट्री अपनी ओर संदेश रखते हैं।",
        "owner": "🕶 निजी ब्राउज़िंग सिर्फ़ मालिक चालू कर सकता है।",
        "chat": "🕶 इस चैट में निजी ब्राउज़िंग उपलब्ध नहीं है (टूल चैट, स्थायी सहायक या समूहों में नहीं)। पहले नई चैट शुरू करें।",
        "usage": "उपयोग: /private on (शुरू), /private off (बंद), /private (स्थिति)",
        "need": "🕶 यह कमांड निजी सामग्री दिखाता है और सिर्फ़ निजी ब्राउज़िंग में चलता है: इसी कंप्यूटर के वेब पेज या टर्मिनल में /private on लिखें, फिर दोबारा कोशिश करें।",
        "ended_idle": "🕶 निजी ब्राउज़िंग बहुत देर निष्क्रिय रही और खत्म हो गई; सामग्री मिटा दी गई।",
        "ended_max": "🕶 निजी ब्राउज़िंग {hours} घंटे पूरे होने पर खत्म हो गई; सामग्री मिटा दी गई।",
        "ended_gone": "🕶 निजी ब्राउज़िंग खत्म हो गई (पेज बंद हुआ या आपने चैट बदली); सामग्री मिटा दी गई।",
        "ended_logout": "🕶 आपने लॉग आउट किया, इसलिए निजी ब्राउज़िंग खत्म हुई और सामग्री मिटा दी गई।",
        "ended_stopped": "🕶 SYNOX रुक गया, इसलिए निजी ब्राउज़िंग खत्म हुई और सामग्री मिटा दी गई।",
        "banner_title": "🕶 निजी ब्राउज़िंग",
        "banner_saved": "सहेजा नहीं जाता: इतिहास, AI स्मृति, जॉब लॉग, दोबारा-कोशिश कतार, बैकअप। “बंद करें” दबाने पर, {idle} मिनट निष्क्रियता के बाद, या पेज बंद करने या चैट बदलने के 2 मिनट बाद मिट जाता है।",
        "banner_kept": "फिर भी रखा जाता है: सुरक्षा लॉग (बिना सामग्री) और AI उपयोग (सिर्फ़ गिनती और टोकन)।",
        "button_end": "निजी ब्राउज़िंग बंद करें",
        "button_start": "🕶 निजी",
        "button_start_title": "निजी ब्राउज़िंग शुरू करें: अब से यह चैट सहेजी नहीं जाएगी (AI अब भी देखता है कि आप क्या लिखते हैं)",
        "other_login": "यह चैट निजी ब्राउज़िंग में है: सिर्फ़ वह ब्राउज़र जिसने इसे शुरू किया, यहाँ पढ़ या लिख सकता है।",
        "no_media": "[निजी ब्राउज़िंग में चित्र और फ़ाइलें नहीं रखी जातीं; यह नहीं दिखाया गया]",
    },
    "ja": {
        "on": "🕶 プライベートブラウズをオンにしました。\nこれ以降このチャットは保存されません：チャット履歴、AI の記憶、ジョブログ、"
              "再実行キュー、バックアップのどこにも残りません。/private off、{idle} 分の放置、ページを閉じるとメモリから消えます。\n"
              "⚠️ ここで入力した文字は AI には見えます。{ai}\n"
              "プライベートなツール（日記を読むなど）の内容はあなたにだけ表示し、AI には渡しません。",
        "ai_sees": "⚠️ ここで入力した文字は AI には見えます。",
        "ai_remote": "お使いの AI はリモートのサービスです：入力した文字はそこに送られ、そのサービスのルールで保存されます。",
        "ai_local": "お使いの AI はこのパソコンか、自分のネットワーク上で動いています。",
        "ai_none": "いまは AI が設定されていません。コマンドだけ使えます。",
        "already": "🕶 このチャットはすでにプライベートブラウズ中です。終了：/private off",
        "off": "🕶 プライベートブラウズを終了し、このチャットの内容を消しました。",
        "not_on": "このチャットではプライベートブラウズはオンになっていません。オンにする：/private on",
        "status_on": "🕶 プライベートブラウズ中（{mins} 分前から；あと {left} 分操作がなければ自動で終了）。終了：/private off",
        "where": "🕶 プライベートブラウズはこのパソコンの Web ページかターミナルでしかオンにできません：Telegram、Discord、スマホの入口は向こう側にメッセージが残ります。",
        "owner": "🕶 プライベートブラウズをオンにできるのはオーナー本人だけです。",
        "chat": "🕶 このチャットではプライベートブラウズを使えません（ツールのチャット、常駐アシスタント、グループは不可）。先に新しいチャットを開いてください。",
        "usage": "使い方：/private on（開始）、/private off（終了）、/private（状態）",
        "need": "🕶 このコマンドはプライベートな内容を表示するため、プライベートブラウズ中だけ使えます：このパソコンの Web ページかターミナルで /private on と入力してから、もう一度実行してください。",
        "ended_idle": "🕶 しばらく操作がなかったのでプライベートブラウズを終了し、内容を消しました。",
        "ended_max": "🕶 プライベートブラウズが {hours} 時間に達したので終了し、内容を消しました。",
        "ended_gone": "🕶 プライベートブラウズを終了しました（ページを閉じたか、別のチャットに移動しました）。内容を消しました。",
        "ended_logout": "🕶 ログアウトしたので、プライベートブラウズも終了し内容を消しました。",
        "ended_stopped": "🕶 SYNOX が停止したので、プライベートブラウズを終了し内容を消しました。",
        "banner_title": "🕶 プライベートブラウズ中",
        "banner_saved": "保存しないもの：チャット履歴、AI の記憶、ジョブログ、再実行キュー、バックアップ。「終了」を押すか、{idle} 分放置するか、ページを閉じる・別のチャットに移って 2 分で消えます。",
        "banner_kept": "残るもの：セキュリティログ（内容なし）と AI の使用量（回数とトークン数だけ）。",
        "button_end": "プライベートブラウズを終了",
        "button_start": "🕶 プライベート",
        "button_start_title": "プライベートブラウズを開始：これ以降このチャットは保存されません（入力した文字は AI には見えます）",
        "other_login": "このチャットはプライベートブラウズ中です：開始したブラウザだけが読んだり入力したりできます。",
        "no_media": "〔プライベートブラウズ中は画像とファイルを保存しないため、表示していません〕",
    },
    "ko": {
        "on": "🕶 비공개 브라우징을 켰습니다.\n이제부터 이 대화는 저장되지 않습니다: 대화 기록, AI 기억, 작업 로그, 재시도 대기열, "
              "백업 어디에도 남지 않습니다. /private off, {idle}분 동안 활동이 없거나 페이지를 닫으면 메모리에서 지워집니다.\n"
              "⚠️ 여기서 입력하는 글은 여전히 AI가 볼 수 있습니다. {ai}\n"
              "비공개 도구(예: 일기 보기)의 내용은 당신에게만 보여 주고 AI에게는 절대 주지 않습니다.",
        "ai_sees": "⚠️ 여기서 입력하는 글은 여전히 AI가 볼 수 있습니다.",
        "ai_remote": "사용 중인 AI는 원격 서비스입니다: 입력한 글이 그 서비스로 보내지고 그 서비스의 규칙대로 보관됩니다.",
        "ai_local": "사용 중인 AI는 이 컴퓨터나 당신의 네트워크에서 돌아갑니다.",
        "ai_none": "지금은 AI가 설정되어 있지 않아 명령만 쓸 수 있습니다.",
        "already": "🕶 이 대화는 이미 비공개 브라우징 중입니다. 끝내기: /private off",
        "off": "🕶 비공개 브라우징을 끝냈고 이 대화의 내용을 지웠습니다.",
        "not_on": "이 대화에서는 비공개 브라우징이 켜져 있지 않습니다. 켜기: /private on",
        "status_on": "🕶 비공개 브라우징 중({mins}분 전부터; {left}분 더 활동이 없으면 자동으로 끝남). 끝내기: /private off",
        "where": "🕶 비공개 브라우징은 이 컴퓨터의 웹 페이지나 터미널에서만 켤 수 있습니다: Telegram, Discord, 휴대폰 입구는 그쪽에 메시지가 남습니다.",
        "owner": "🕶 비공개 브라우징은 소유자 본인만 켤 수 있습니다.",
        "chat": "🕶 이 대화에서는 비공개 브라우징을 쓸 수 없습니다(도구 대화, 상주 도우미, 그룹은 불가). 먼저 새 대화를 여세요.",
        "usage": "사용법: /private on(시작), /private off(끝내기), /private(상태)",
        "need": "🕶 이 명령은 비공개 내용을 보여 주므로 비공개 브라우징에서만 쓸 수 있습니다: 이 컴퓨터의 웹 페이지나 터미널에서 /private on 을 입력한 뒤 다시 실행하세요.",
        "ended_idle": "🕶 오랫동안 활동이 없어 비공개 브라우징을 끝냈고 내용을 지웠습니다.",
        "ended_max": "🕶 비공개 브라우징이 {hours}시간에 도달해 끝났고 내용을 지웠습니다.",
        "ended_gone": "🕶 비공개 브라우징이 끝났습니다(페이지를 닫았거나 다른 대화로 옮겼습니다). 내용을 지웠습니다.",
        "ended_logout": "🕶 로그아웃해서 비공개 브라우징도 끝났고 내용을 지웠습니다.",
        "ended_stopped": "🕶 SYNOX가 멈춰서 비공개 브라우징이 끝났고 내용을 지웠습니다.",
        "banner_title": "🕶 비공개 브라우징 중",
        "banner_saved": "저장하지 않음: 대화 기록, AI 기억, 작업 로그, 재시도 대기열, 백업. ‘끝내기’를 누르거나, {idle}분 동안 활동이 없거나, 페이지를 닫거나 다른 대화로 옮기고 2분이 지나면 지워집니다.",
        "banner_kept": "남는 것: 보안 로그(내용 없음)와 AI 사용량(횟수와 토큰 수만).",
        "button_end": "비공개 브라우징 끝내기",
        "button_start": "🕶 비공개",
        "button_start_title": "비공개 브라우징 시작: 이제부터 이 대화는 저장되지 않습니다(입력한 글은 여전히 AI가 봅니다)",
        "other_login": "이 대화는 비공개 브라우징 중입니다: 시작한 브라우저만 읽거나 입력할 수 있습니다.",
        "no_media": "[비공개 브라우징 중에는 이미지와 파일을 저장하지 않아 표시하지 않았습니다]",
    },
}


def lang_of(root: Optional[str] = None) -> str:
    """SYNOX 資料夾的 lang.txt（安裝時選的語言）；沒有、讀不了、不認得＝zh-TW。"""
    try:
        from synox.wizard import i18n
        if root is None:
            from synox.config import ROOT as root
        found = i18n.read_lang(i18n.lang_path(str(root))) if root and os.path.isdir(str(root)) else None
        return found if found in TEXTS else DEFAULT
    except Exception:
        return DEFAULT


def t(key: str, lang: Optional[str] = None, **fmt) -> str:
    lang = lang if lang in TEXTS else DEFAULT
    chain = (lang,) if lang == DEFAULT else (lang, "en", DEFAULT)
    text = key
    for code in chain:
        found = TEXTS.get(code, {}).get(key)
        if found is not None:
            text = found
            break
    return text.format(**fmt) if fmt else text


__all__ = ["DEFAULT", "TEXTS", "lang_of", "t"]
