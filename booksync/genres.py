"""Map publisher and catalog subject headings to conservative, editable genres."""

import re

from .normalize import genres


# Match headings and common catalog subdivisions, never a place, era or character alone.
_ALIASES = {
    "Mystery": "detective and mystery stories|detective and mystery fiction|mystery and detective|mystery fiction|detective fiction|cozy mystery|mysteries",
    "Crime": "crime fiction|crime stories",
    "True Crime": "true crime stories",
    "Thriller": "thrillers|thrillers (fiction)|suspense|suspense fiction|suspense stories",
    "Science Fiction": "sci fi|scifi|science fiction stories|science fiction, american|space opera|cyberpunk",
    "Fantasy": "fantasy fiction|fantasy stories|epic fantasy|high fantasy|urban fantasy",
    "Historical Fiction": "fiction, historical|historical novels|historical fiction, american",
    "Horror": "horror stories|horror fiction|ghost stories",
    "Romance": "love stories|romance fiction|romance novels",
    "Adventure": "adventure stories|action and adventure|action and adventure fiction",
    "Literary Fiction": "fiction, literary",
    "Short Stories": "short fiction|short stories, american",
    "Classics": "classic literature|classic fiction",
    "Dystopian": "dystopias|dystopian fiction",
    "Young Adult": "young adult fiction|young adult literature|ya fiction",
    "Children’s": "juvenile fiction|juvenile literature|children's literature|children's fiction|children's stories",
    "Memoir": "memoirs|personal narratives|autobiography|autobiographies",
    "Biography": "biographies|biography and autobiography",
    "Travel": "travel writing|travel literature|description and travel|travelers",
    "History": "world history",
    "Humor": "humour|humorous fiction|humorous stories|wit and humor",
    "Comics": "graphic novels|comic books, strips, etc|comics and graphic novels",
    "Science": "popular science",
    "Technology": "computers|computer science",
    "Business": "business and economics",
    "Self-Help": "personal development",
    "Cooking": "cookbooks|cookery",
    "Poetry": "poems",
    "Drama": "plays",
    "Nature": "natural history",
    "Religion": "religion and spirituality",
    "Philosophy": "",
    "Psychology": "",
    "Politics": "political science",
    "Essays": "",
    "Art": "",
    "Music": "",
    "Fiction": "novels|general fiction",
    "Nonfiction": "non fiction|juvenile nonfiction|nonfiction literature",
}


def key(value):
    return " ".join(
        re.sub(
            r"[-_&]+", " ", value.casefold().replace("’", "'").replace("&", " and ")
        ).split()
    ).strip(" .")


LABELS = {
    key(alias): label
    for label, aliases in _ALIASES.items()
    for alias in [label, *aliases.split("|")]
    if alias
}


def classify(raw):
    found = {}
    for heading in raw.split(";"):
        for part in re.split(r"--|—|\s*/\s*", heading):
            name = key(part)
            label = LABELS.get(name)
            if not label and name.startswith("fiction, "):
                label = LABELS.get(name[9:])
            if label:
                found[label] = None
    if len(found) > 1:
        for generic in ("Fiction", "Nonfiction"):
            found.pop(generic, None)
    return "; ".join(found)


def headings(item):
    values = []
    for field in ("genres", "subjects"):
        raw = item.get(field) or []
        if isinstance(raw, str):
            raw = [raw]
        values.extend(v for v in raw if isinstance(v, str))
    return genres("; ".join(values))
