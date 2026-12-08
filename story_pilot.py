"""Event-driven starter quest helper. Only use on servers permitting automation."""
import math
import re

def normalize(value):
    return " ".join(re.sub(r"\{[0-9a-fA-F]{6,8}\}", "", str(value or "")).casefold().replace("ё", "е").split())

START = "подойти к дяде славе"
RETURN_SLAVA = "вернуться к дяде славе"
# Observed in the two Novgorod tutorial recordings. Repeated tasks are
# distinguished by server context, not a guessed step counter.
STORY_STAGES = {
    START: "walk",
    "перекусить в уличном киоске": "walk",
    RETURN_SLAVA: "return",
    "подойти к парковке автомобилей": "walk",
    'сесть в "ласточку" дяди славы': "vehicle_entry",
    "заведите двигатель автомобиля": "engine",
    'отправиться в магазин "24/7"': "drive",
    "выйти из магазина": "walk",
    "сесть в автомобиль": "vehicle_entry",
    "отправиться в стайлинг-центр": "drive",
    "ехать на заправку": "drive",
    "отъехать от заправки": "drive",
    "купить канистру с бензином": "walk",
    'войти в магазин "24/7"': "walk",
    'выйти из магазина "24/7"': "walk",
    "отправиться в арзамас": "drive",
    "отправиться к шахте": "drive",
    "войти в шахту": "walk",
    "переодеться в рабочую форму": "work",
    "сдайте руду на ленту": "work",
    "уволиться с работы и сдать форму": "work",
    "выйти из шахты": "walk",
    "нажми [получить], чтобы открыть свой подарок": "reward",
}

def stage_kind(task):
    return STORY_STAGES.get(normalize(task).replace("«", '"').replace("»", '"'))
MOVE = ("подой", "дой", "добер", "отправ", "пройд", "посет", "поговор", "следуй", "иди", "идти", "найди", "направ")
CONTINUE = frozenset(("далее", "продолжить", "дальше", "начать", "начать задание", "продолжить обучение", "принять задание", "выполнить задание", "продолжить разговор"))
FINISH = ("обучение завершено", "начальные квесты завершены", "сюжетная линия завершена")

def finite_coords(values, count):
    return isinstance(values, (list, tuple)) and len(values) >= count and all(type(x) in (int, float) and math.isfinite(x) for x in values[:count])

def select_story_target(task, checkpoint, race_checkpoint, labels,
                        map_icons=(), player_position=None):
    """Choose a server-supplied target, matching the tutorial marker to its NPC."""
    for source, point in (("checkpoint", checkpoint), ("race checkpoint", race_checkpoint)):
        if finite_coords(point, 4) and point[3] > 0:
            return tuple(point[:4]), source
    task = normalize(task)
    if task not in (START, RETURN_SLAVA):
        # The recordings do not establish that type 85 is exclusive to quests.
        # Only accept a single nearby marker for a recognized pedestrian stage.
        if stage_kind(task) == "walk" and finite_coords(player_position, 3):
            markers = {tuple(icon["position"][:3]) for icon in map_icons
                       if icon.get("type") == 85 and finite_coords(icon.get("position"), 3)}
            if len(markers) == 1:
                point = next(iter(markers))
                if math.dist(point, player_position[:3]) <= 35 and abs(point[2]-player_position[2]) <= 3:
                    return (*point, 0.75), "ближняя метка карты 85"
        return None, None
    matches = set()
    for label in labels:
        name = normalize(str(label.get("text") or "").splitlines()[0]
                         if str(label.get("text") or "").splitlines() else "")
        if name not in ("дядя слава", "дядя славa"):
            continue
        if label.get("attached") or not finite_coords(label.get("position"), 3):
            continue
        matches.add(tuple(label["position"][:3]))
    # The observed initial quest uses map marker type 85. Its location must
    # correspond to a known Slava label; otherwise do not guess.
    marker_targets = set()
    for icon in map_icons:
        pos = icon.get("position")
        if icon.get("type") != 85 or not finite_coords(pos, 3):
            continue
        target = tuple(pos[:3])
        if any(math.dist(target, npc) <= 8 for npc in matches):
            marker_targets.add(target)
    if len(marker_targets) == 1:
        marker = next(iter(marker_targets))
        nearby_npcs = [npc for npc in matches if math.dist(marker, npc) <= 8]
        # Once at the map marker, approach the matching NPC itself.
        # Continue toward the NPC rather than oscillating between both points.
        if len(nearby_npcs) == 1 and finite_coords(player_position, 3):
            npc = nearby_npcs[0]
            if (math.dist(player_position[:3], marker) <= 1.25
                    or math.dist(player_position[:3], npc) <= math.dist(marker, npc) + 0.5):
                return (*npc, 0.5), "подход непосредственно к Дяде Славе"
        return (*marker, 0.75), "метка карты 85 — Дядя Слава"
    if len(marker_targets) > 1:
        return None, None
    if len(matches) == 1:
        return (*next(iter(matches)), 2.0), "3D-подпись Дядя Слава"
    if finite_coords(player_position, 3):
        nearby = [point for point in matches if math.dist(point, player_position[:3]) <= 35]
        if len(nearby) == 1:
            return (*nearby[0], 1.0), "ближайшая 3D-подпись Дядя Слава"
    return None, None


def nearby_pickups(api, position, radius=3.0):
    """Use only IDs and coordinates of actual streamed pickups."""
    if not finite_coords(position, 3):
        return []
    found = []
    for pickup_id, item in api.getallpickups().items():
        if type(pickup_id) is not int or pickup_id < 0 or not isinstance(item, dict):
            continue
        point = tuple(item.get(k) for k in ("x", "y", "z"))
        if finite_coords(point, 3):
            distance = math.dist(position[:3], point)
            if distance <= radius:
                found.append({"id": pickup_id, "position": point, "distance": round(distance, 2),
                              "model": item.get("model_id")})
    return sorted(found, key=lambda p: p["distance"])


class StoryPilot:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.active = False
        self.status = "Ожидание первого задания" if enabled else "Выключено"
        self.task = None
        self.walk_key = self.npc_key = self.dialog_key = None
        self.interact_key = None

    def pause(self, api, reason="Остановлено вручную"):
        self.enabled = False
        self.status = reason
        if self.walk_key is not None:
            api.StopMoveToCoord()

    def resume(self):
        self.enabled = True
        self.status = "Ожидание задания"
        self.walk_key = self.npc_key = self.dialog_key = None
        self.interact_key = None

    def reset_connection(self):
        self.active = False
        self.task = None
        self.walk_key = self.npc_key = self.dialog_key = None
        self.interact_key = None
        if self.enabled:
            self.status = "Ожидание первого задания после подключения"

    def tick(self, api, task, checkpoint, npc, offered, frozen, target_source=None, textdraws=()):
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
            self.interact_key = None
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
        kind = stage_kind(task)
        if frozen is True:
            self.status = "Ожидание разблокировки управления"
            return
        sync = api.getbotsyncstate()
        if kind in ("vehicle_entry", "engine", "work", "reward"):
            self.status = "Этап распознан; требуется подтверждённое действие: " + task[:120]
            return
        if kind == "drive" or (kind == "return" and sync != "onfoot"):
            self.status = "Этап распознан; необходим дорожный маршрут: " + task[:120]
            return
        if sync != "onfoot":
            self.status = "Ожидание пешего управления"
            return
        if kind not in ("walk", "return") and not task.startswith(MOVE):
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
            if task in (START, RETURN_SLAVA) and target_source in (
                    "подход непосредственно к Дяде Славе", "3D-подпись Дядя Слава",
                    "ближайшая 3D-подпись Дядя Слава"):
                if self.interact_key is not None:
                    self.status = "Взаимодействие отправлено; ожидание диалога Дяди Славы"
                    return
                # Prefer a real, explicitly offered interaction button.
                choices = [key for key, text, selectable in textdraws
                           if type(key) is int and selectable and normalize(text) in
                           ("взаимодействовать", "взаимодействие", "поговорить", "поговорить с дядей славой")]
                if len(choices) == 1:
                    self.interact_key = ("textdraw", choices[0])
                    api.sendClickTextdraw(choices[0])
                    self.status = f"Взаимодействие с Дядей Славой: кнопка {choices[0]}"
                    return
                # Never confuse a map icon or 3D label ID with a pickup ID.
                pickups = nearby_pickups(api, position)
                if len(choices) == 0 and len(pickups) == 1:
                    pickup = pickups[0]
                    self.interact_key = ("pickup", pickup["id"])
                    api.pickup_interact(pickup["id"])
                    self.status = f"Взаимодействие с Дядей Славой: pickup {pickup['id']}"
                else:
                    self.status = ("У Дяди Славы; однозначная кнопка не найдена; "
                                   f"кнопок: {len(choices)}, ближайших pickup: {len(pickups)}")
                return
            self.status = "У контрольной точки; ожидание нового события"
            return
        key = (task, target)
        if key == self.walk_key:
            self.status = "Движение к контрольной точке; ожидание события"
            return
        api.MoveToCoord(*target, mode="walk", stop_on_dialog=True)
        self.walk_key = key
        self.status = "Движение к контрольной точке: " + task[:120]
