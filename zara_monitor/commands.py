"""Wishlist commands sent to the Telegram bot.

The repository and its logs are public, so message text is never printed, and only the
product, size and colour of a valid command are saved.
"""
import hashlib
import re

from . import wishlist
from .arrivals import SECTIONS
from .wishlist import WishlistError, normalize

HELP = """Щоб додати товар, надішліть артикул, розмір і, за бажанням, колір:

2753/522 L
2753/522 S,M
2753/522 M čierna
2753/522 any

Замість артикула можна посилання.

Команди:
/list
/remove <посилання або артикул> [розмір]
/clear видалити весь список

Повідомлення читаю раз на кілька хвилин, тому відповідь не миттєва."""

ADD_USAGE = "Напишіть розмір так:\n2753/522 XS\n'any' означає будь-який."
ARTICLE = re.compile(r"\d{4,5}[/-]?\d{3}(?:[/-]?\d{3})?")
PRINTED_ARTICLE = re.compile(r"(?<!\d)\d{4}/\d{3}(?:/\d{3})?(?!\d)")
SIZE_WORD = re.compile(r"any|X{0,3}[SL]|M|[2-5]XL|\d{2}", re.I)
SEVERAL_SIZES = re.compile(r"(?:X{0,3}[SL]|M|[2-5]XL|\d{2})(?: (?:X{0,3}[SL]|M|[2-5]XL|\d{2}))+", re.I)
# These end up in a public file, so don't accept a whole sentence
MAX_FIELD_LENGTH = 40
MAX_REPLY_LENGTH = 3500


SOLD_OUT = " ❌"  # marks a size button that is not in stock right now


def size_question(reference):
    """Asked when the product itself can't be read for its sizes."""
    return f"Який розмір? Натисніть кнопку або напишіть свій.\nТовар: {reference}"


ALL_COLORS = "Усі кольори"


BUTTONS = {"📋 Список": "/list", "❓ Допомога": "/help", "🗑️ Очистити список": "/clear"}


def short_id(item):
    return hashlib.sha256(item.key.encode()).hexdigest()[:6]


def split_arguments(words, bare=False):
    """Return (reference, sizes, color) from the words after a command."""
    # Zara's share button puts text before the link
    start = next((i for i, word in enumerate(words) if "zara.com/" in word.lower()), 0)
    if not words:
        raise WishlistError("Після команди надішліть посилання або артикул Zara.")
    reference, rest = words[start], words[start + 1 :]
    code, variant, color_number = wishlist.parse_reference(reference)

    color = ""
    for index, word in enumerate(rest):
        if word.lower().rstrip(":") in ("color", "colour", "колір"):
            rest, color = rest[:index], " ".join(rest[index + 1 :])
            break
    sizes = " ".join(rest).strip(" ,")
    if bare and not color:
        # Without the word "color": leading sizes, and whatever follows is the colour
        parts = [part for part in re.split(r"[ ,]+", sizes) if part]
        count = 0
        while count < len(parts) and SIZE_WORD.fullmatch(parts[count]):
            count += 1
        if 0 < count < len(parts):
            sizes, color = ",".join(parts[:count]), " ".join(parts[count:])
    if SEVERAL_SIZES.fullmatch(sizes):
        sizes = sizes.replace(" ", ",")  # "XS S" is two sizes, "ONE SIZE ONLY" is one
    if any(len(part.strip()) > MAX_FIELD_LENGTH for part in [color, *sizes.split(",")]):
        raise WishlistError("Розмір або колір задовгий. " + ADD_USAGE)

    if "zara.com/" in reference.lower():
        # Rebuilt, so share and tracking parameters don't get published
        reference = wishlist.Item(code, (), variant).url
    elif wishlist.is_printed_code(reference):
        reference = wishlist.display_code(code) + (f"/{color_number}" if color_number else "")
    else:
        reference = code + color_number  # a full code, whose first digit must be kept
    return reference, sizes, color


class Commands:
    def __init__(self, path, state, chat_id):
        self.path = path
        self.state = state
        self.chat_id = str(chat_id)

    def process(self, updates):
        """Apply the commands to the wishlist file and return the replies."""
        replies = []
        for update in updates:
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            text = message.get("text")
            if str(chat.get("id")) != self.chat_id or not text:
                continue
            # An anonymous group admin looks like a bot, but is sent on behalf of the group
            as_group = str((message.get("sender_chat") or {}).get("id")) == self.chat_id
            if (message.get("from") or {}).get("is_bot") and not as_group:
                continue
            try:
                reply = self.answer(text, private=chat.get("type") == "private")
            except WishlistError as error:
                reply = f"❌ {error}"
            except Exception as error:
                # One bad message must not block every message after it
                print(f"::warning::A Telegram command failed ({type(error).__name__})")
                reply = "❌ Не зрозумів повідомлення. Приклади: /help"
            if reply:
                replies += split_reply(reply)
        return replies

    def answer(self, text, private):
        words = BUTTONS.get(text.strip(), text).split()
        if not words:
            return None
        if not words[0].startswith("/"):
            awaiting = self.state.data.get("awaiting")
            if isinstance(awaiting, dict):  # the answer to "which size?"
                size = text.strip().removesuffix(SOLD_OUT.strip()).strip()
                colors = awaiting.get("colors")
                if colors:  # "which colour?" comes before the sizes
                    wanted = next((c for c in [*colors, ALL_COLORS] if normalize(c) == normalize(size)), None)
                    if wanted:
                        awaiting.pop("colors")
                        awaiting["color"] = "" if wanted == ALL_COLORS else wanted
                        self.state.data["ask"] = awaiting["ref"]
                        self.state.save()
                        return None
                # A button: the whole text is one size, however Zara spells it
                offered = next((s for s in awaiting["sizes"] if normalize(s) == normalize(size)), None)
                if offered:
                    return self.add_offered(awaiting["ref"], offered, awaiting.get("color") or "")
                if SIZE_WORD.fullmatch(words[0].rstrip(",")):
                    chosen = awaiting.get("color")
                    if chosen and not any(w.lower().rstrip(":") in ("color", "colour", "колір") for w in words):
                        words = [*words, "color", *chosen.split()]
                    return self.add([awaiting["ref"], *words], bare=True)
            if re.match(r"(https?://)?([\w-]+\.)*zara\.com/", words[0], re.I):
                return self.add(words, bare=True)  # a link and a size are enough
            if words[0].lower().rstrip(".:") == "ref" and len(words) > 1:
                words = words[1:]  # copied from the product page together with "REF."
            if ARTICLE.fullmatch(words[0].rstrip(",")):
                return self.add([words[0].rstrip(","), *words[1:]], bare=True)
            found = PRINTED_ARTICLE.search(text)
            if found:  # "REF.5251/021/700", or a product name before the article
                return self.add([found.group(), *text[found.end() :].split()], bare=True)
            return HELP if private else None

        command = words[0].split("@")[0].lower()
        if command == "/add":
            return self.add(words[1:])
        if command == "/list":
            return self.show()
        if command == "/clear":
            return "Видалити ВЕСЬ список? Щоб підтвердити, натисніть /clear_yes"
        if command == "/clear_yes":
            wishlist.write(self.path, [])
            return "🗑️ Список очищено."
        if command == "/remove":
            return self.remove(words[1:])
        if command.startswith("/remove_"):
            return self.remove_by_id(command[len("/remove_") :])
        if command.startswith("/new"):
            return "Сповіщення про новинки в цій версії вимкнені."
        if command == "/new":
            return self.follow(words[1:]) if words[1:] else self.show_new()
        if command == "/new_off":
            return self.unfollow(words[1:])
        if command.startswith("/new_off_"):
            return self.unfollow([command[len("/new_off_") :]])
        if command.startswith("/new_"):
            return self.follow([command[len("/new_") :]])
        if command in ("/start", "/help") or private:
            return HELP
        return None

    def forget_question(self):
        asked = self.state.data.pop("ask", None)
        if self.state.data.pop("awaiting", None) or asked:
            self.state.save()

    def add_offered(self, reference, size, color):
        wishlist.add(self.path, reference, [size], color)
        self.forget_question()
        details = f"розмір {size}" + (f", колір {color}" if color else "")
        return f"✅ Додано {reference} ({details}). Зараз перевірю."

    def add(self, words, bare=False):
        reference, sizes, color = split_arguments(words, bare)
        if not sizes:
            if color:
                return ADD_USAGE
            # The check that follows in the same run reads the sizes and asks
            self.state.data["ask"] = reference
            self.state.data["awaiting"] = {"ref": reference, "sizes": []}
            self.state.save()
            return None
        wishlist.add(self.path, reference, sizes, color)
        self.forget_question()
        details = f"розмір {', '.join(size.strip() for size in sizes.split(','))}"
        if color:
            details += f", колір {color}"
        if self.state.data["halted"]:
            following = "⚠️ Перевірки зупинені, бо сайт Zara змінився."
        else:
            following = "Зараз перевірю."
        return f"✅ Додано {reference} ({details}). {following}"

    def remove(self, words):
        if not words:
            return "Надішліть /list і натисніть команду видалення під товаром."
        reference, sizes, color = split_arguments(words)
        try:
            wishlist.remove(self.path, reference, sizes, color)
        except WishlistError as error:
            return f"❌ {error}. Надішліть /list і натисніть команду видалення під товаром."
        return f"🗑️ Видалено {reference}" + (f" (розмір {sizes})" if sizes else "") + "."

    def remove_by_id(self, wanted):
        entries, kept = wishlist.read(self.path), []
        for entry in entries:
            try:
                if short_id(wishlist.parse_item(entry)) == wanted:
                    continue
            except WishlistError:
                pass
            kept.append(entry)
        if len(kept) == len(entries):
            return "❌ Цього товару вже немає у списку. Дивіться /list."
        wishlist.write(self.path, kept)
        return "🗑️ Видалено."

    def show_new(self):
        followed = wishlist.read_new(self.path)
        lines = ["🆕 Get notified about new products. Tap to switch on or off:"]
        for key, section in SECTIONS.items():
            if key in followed:
                lines.append(f"✅ {section.title}: /new_off_{key}")
            else:
                lines.append(f"▫️ {section.title}: /new_{key}")
        if self.state.data.get("new_halted"):
            lines.append("🛑 Stopped right now, because Zara's New pages changed.")
        return "\n".join(lines)

    def follow(self, words):
        wanted = section_keys(words)
        if wanted and wanted[0] == "off":
            return self.unfollow(wanted[1:])
        if wanted == ["all"]:
            wanted = list(SECTIONS)
        if not wanted or any(key not in SECTIONS for key in wanted):
            return "❌ I don't know that section.\n\n" + self.show_new()
        followed = wishlist.read_new(self.path)
        added = [key for key in dict.fromkeys(wanted) if key not in followed]
        if not added:
            return "You already follow that. Send /new to see the sections."
        wishlist.write_new(self.path, followed + added)
        reply = f"✅ Following new products in {', '.join(SECTIONS[key].title for key in added)}."
        if self.state.data["halted"] or self.state.data.get("new_halted"):
            return reply + " ⚠️ It's stopped right now, because Zara's website changed."
        return reply + " I'm saving what is there now, so you only hear about the next ones."

    def unfollow(self, words):
        followed, unwanted = wishlist.read_new(self.path), section_keys(words)
        if not unwanted or unwanted == ["all"]:
            unwanted = followed
        removed = [key for key in followed if key in unwanted]
        if not removed:
            return "You don't follow that. Send /new to see the sections."
        wishlist.write_new(self.path, [key for key in followed if key not in removed])
        titles = [SECTIONS[key].title if key in SECTIONS else key for key in removed]
        return f"🔕 Stopped following new products in {', '.join(titles)}."

    def show(self):
        items, problems = wishlist.load(self.path)
        blocks = [self.describe(item) for item in items]
        if problems:
            blocks.append("Помилкові записи у wishlist.yaml:\n" + "\n".join(problems))
        if not blocks:
            blocks.append("Список порожній.\n" + HELP)
        followed = [SECTIONS[key].title for key in wishlist.read_new(self.path) if key in SECTIONS]
        if followed:
            blocks.append(f"🆕 New products: {', '.join(followed)}. Change: /new")
        if self.state.data["halted"]:
            blocks.insert(0, "🛑 Перевірки зупинені: сайт Zara змінився.")
        return "\n\n".join(blocks)

    def describe(self, item):
        saved = self.state.data["items"].get(item.key, {})
        title = saved.get("name") or wishlist.display_code(item.code)
        if item.color:
            title += f" ({item.color})"
        available = {key.partition(":")[2] for key in saved.get("available", [])}
        if f"missing:{item.key}" in self.state.data["notices"]:
            status = "не знайдено на сайті"
        elif not saved.get("name"):
            status = "ще не перевірено"
        elif available:
            status = f"є: {', '.join(sorted(size.upper() for size in available))}"
        else:
            status = "чекаю на появу"
        prices = sorted(set(saved.get("prices", {}).values()))
        if prices:
            shown = f"{prices[0] / 100:.2f}".replace(".", ",")
            if len(prices) > 1:
                shown += "–" + f"{prices[-1] / 100:.2f}".replace(".", ",")
            status += f"\nЦіна: {shown} €"
        return (
            f"• {title}\nРозмір {', '.join(item.sizes)}: {status}\n"
            f"{item.page_url(saved)}\nВидалити: /remove_{short_id(item)}"
        )


def section_keys(words):
    return [key for key in " ".join(words).replace(",", " ").lower().split() if key]


def split_reply(text):
    """Split a long list between items, as Telegram limits the length of a message."""
    parts = [""]
    for block in text.split("\n\n"):
        if parts[-1] and len(parts[-1]) + len(block) > MAX_REPLY_LENGTH:
            parts.append("")
        parts[-1] += ("\n\n" if parts[-1] else "") + block
    return parts
