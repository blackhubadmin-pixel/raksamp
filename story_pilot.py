"""Event-driven starter quest helper. Only use on servers permitting automation."""
import math
import re

def normalize(value):
    return " ".join(re.sub(r"\{[0-9a-fA-F]{6,8}\}", "", str(value or "")).casefold().replace("ё", "е").split())

START = "подойти к дяде славе"
MOVE = ("подой", "дой", "добер", "отправ", "пройд", "посет", "поговор", "следуй", "иди", "идти", "найди", "направ")
CONTINUE = frozenset(("далее", "продолжить", "дальше", "начать", "начать задание", "продолжить обучение", "принять задание", "выполнить задание", "продолжить разговор"))
FINISH = ("обучение завершено", "начальные квесты завершены", "сюжетная линия завершена")

def finite_coords(values, count):
    return isinstance(values, (list, tuple)) and len(values) >= count and all(type(x) in (int, float) and math.isfinite(x) for x in values[:count])

def select_story_target(task, checkpoint, race_checkpoint, labels):
    """Choose actual server coordinates, never an arbitrary map icon."""
    for source, point in (("checkpoint", checkpoint), ("race checkpoint", race_checkpoint)):
        if finite_coords(point, 4) and point[3] > 0:
            return tuple(point[:4]), source
    if normalize(task) == START:
        matches = set()
        for label in labels:
            if normalize(label.get("text")) not in ("дядя слава", "дядя славa"):
                continue
            if label.get("attached") or not finite_coords(label.get("position"), 3):
                continue
            matches.add(tuple(label["position"][:3]))
        if len(matches) == 1:
            return (*next(iter(matches)), 2.0), "3D-подпись Дядя Слава"
    return None, None


class StoryPilot:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.active = False
        self.status = "Ожидание первого задания" if enabled else "Выключено"
        self.task = None
        self.walk_key = self.npc_key = self.dialog_key = None

    def pause(self, api, reason="Остановлено вручную"):
        self.enabled = False
        self.status = reason
        if self.walk_key is not None:
            api.StopMoveToCoord()

    def resume(self):
        self.enabled = True
        self.status = "Ожидание задания"
        self.walk_key = self.npc_key = self.dialog_key = None

    def reset_connection(self):
        self.active = False
        self.task = None
        self.walk_key = self.npc_key = self.dialog_key = None
        if self.enabled:
            self.status = "Ожидание первого задания после подключения"

    def tick(self, api, task, checkpoint, npc, offered, frozen):
        if not self.enabled:
            return
        task = normalize(task)
        if not self.active:
            if START not in task:
                self.status = "Ожидание задания «Подойти к дяде Славе»"
                return
            self.active = True
        if any(x in task for x in FINISH):
            self.pause(api, "Сервер сообщил о завершении обучения")
            self.active = False
            return
        if not task:
            self.status = "Ожидание следующего задания"
            return
        if task != self.task:
            self.task = task
            self.walk_key = None
        dialog = api.GetDialog()
        if dialog and dialog.get("dialog_id") not in (None, -1, 65535):
            title = normalize(dialog.get("dialog_title"))
            info = normalize(dialog.get("dialog_info"))
            b1 = normalize(dialog.get("dialog_button1"))
            b2 = normalize(dialog.get("dialog_button2"))
            style = dialog.get("dialog_style")
            # Empty snapshots do not present an actionable dialog.
            # Do not send a response to them; continue through normal movement checks.
            if title or info or b1 or b2 or style not in (None, 0):
                key = (dialog.get("dialog_id"), dialog.get("updated_at"), title, info, b1, b2)
                if key == self.dialog_key:
                    self.status = "Ожидание ответа на диалог"
                    return
                quest_context = any(x in title + " " + info for x in
                                    ("обучение", "задание", "квест", "дядя слава", "дяде славе"))
                single_continue = not title and not b2 and b1 in CONTINUE
                if (style == 0 and b1 in CONTINUE
                        and (quest_context or single_continue)):
                    self.dialog_key = key
                    sent = api.SendDialogResponse(r=1, i="")
                    self.status = ("Ответ на диалог отправлен" if sent else
                                   "Движок не подтвердил отправку ответа")
                else:
                    self.status = (f"Нужен ручной ответ: ID={dialog.get('dialog_id')}, "
                                   f"тип={style}, заголовок={title[:80] or '(пусто)'}, "
                                   f"текст={info[:160] or '(пусто)'}, "
                                   f"кнопки={b1[:50] or '(пусто)'} / {b2[:50] or '(пусто)'}")
                return
            self.dialog_key = None
        else:
            self.dialog_key = None
        if npc:
            name, labels = npc
            if labels:
                key = (name, tuple(labels))
                if key == self.npc_key:
                    self.status = "Ожидание следующей реплики NPC"
                    return
                choices = []
                for label in labels:
                    match = re.fullmatch(r"(.*) \(ID (-?\d+)\)", label)
                    if match and normalize(match[1]) in CONTINUE and int(match[2]) in offered:
                        choices.append(int(match[2]))
                if len(choices) == 1:
                    self.npc_key = key
                    api.send_npc_dialog_response(choices[0])
                    self.status = "Ответ NPC отправлен"
                else:
                    self.status = "Нужен ручной выбор ответа NPC"
                return
        else:
            self.npc_key = None
        if frozen is True or api.getbotsyncstate() != "onfoot":
            self.status = "Ожидание пешего управления"
            return
        if not task.startswith(MOVE):
            self.status = "Нераспознанный этап: " + task[:120]
            return
        if not finite_coords(checkpoint, 4) or checkpoint[3] <= 0:
            self.status = "Ожидание контрольной точки: " + task[:120]
            return
        position = api.getbotposition()
        if not finite_coords(position, 3):
            self.status = "Ожидание координат персонажа"
            return
        target = tuple(checkpoint[:3])
        radius = max(0.5, min(float(checkpoint[3]), 5.0))
        if math.dist(position[:3], target) <= radius:
            self.status = "У контрольной точки; ожидание нового события"
            return
        key = (task, target)
        if key == self.walk_key:
            self.status = "Движение к контрольной точке; ожидание события"
            return
        api.MoveToCoord(*target, mode="walk", stop_on_dialog=True)
        self.walk_key = key
        self.status = "Движение к контрольной точке: " + task[:120]
