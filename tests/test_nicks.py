import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from helpers import check, summary
import main

# parse_nick_lines: формат Name_Surname, длина ≤ 32, дубли, порядок
nicks, bad = main.parse_nick_lines("Ivan_Ivanov\nPetr_Petrov\nIvan_Ivanov")
check("nicks parsed", nicks == ["Ivan_Ivanov", "Petr_Petrov"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Destructiv_Destructiv\nMaria_Smirnova")
check("long Name_Surname ok", nicks == ["Destructiv_Destructiv", "Maria_Smirnova"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbb")
check("32-char nick ok", nicks == ["Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbb"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbbb")
check("33-char nick rejected", nicks == [] and bad == "Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbbb", (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaa_Bbb_Ccc")
check("multi-underscore rejected", nicks == [] and bad == "Aaa_Bbb_Ccc", (nicks, bad))

nicks, bad = main.parse_nick_lines("Ivan_Ivanov\nBadNick\nPetr_Petrov")
check("bad token reported", nicks == [] and bad == "BadNick", (nicks, bad))

nicks, bad = main.parse_nick_lines("Ivan_Ivanov\n\n  \nPetr_Petrov")
check("blank lines skipped", nicks == ["Ivan_Ivanov", "Petr_Petrov"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("ivan_ivanov\nIvan_Ivanov")
check("dedupe casefold", nicks == ["ivan_ivanov"] and bad is None, (nicks, bad))

# nick_tokens: JSON-список, JSON-объект со списком, маппинг {ник: что-то}, plain text
check("json list", main.nick_tokens('["A_B", "C_D"]') == ["A_B", "C_D"],
      main.nick_tokens('["A_B", "C_D"]'))
check("json dict with list", main.nick_tokens('{"nicks": ["A_B", "C_D"]}') == ["A_B", "C_D"],
      main.nick_tokens('{"nicks": ["A_B", "C_D"]}'))
check("json nick mapping", main.nick_tokens('{"A_B": 1, "C_D": {"x": 2}}') == ["A_B", "C_D"],
      main.nick_tokens('{"A_B": 1, "C_D": {"x": 2}}'))
check("plain text split", main.nick_tokens("A_B\n\nC_D") == ["A_B", "C_D"], main.nick_tokens("A_B\n\nC_D"))
check("json strings inside", main.nick_tokens('{"list": ["A_B C_D"]}') == ["A_B", "C_D"],
      main.nick_tokens('{"list": ["A_B C_D"]}'))

summary()
