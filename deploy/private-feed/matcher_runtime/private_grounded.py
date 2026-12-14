"""PDF matching ranks existing résumé wording; it never rewrites a claim."""
from copy import deepcopy
import re
from unicodedata import normalize

WORD = re.compile(r"[\w]+(?:[.#+][\w#+]*)*", re.UNICODE)
COMMON = frozenset("with using and from the you your our this that for must have role will related required".split())


def words(text):
    raw = WORD.findall(normalize("NFKC", text).casefold())
    return [token.rstrip(".") for token in raw]


def grounded_order(original, source, job):
    if not isinstance(original, dict) or not isinstance(source, str) or len(source) > 12000:
        raise ValueError("Extracted source unavailable")
    source_text = " " + " ".join(words(source)) + " "
    result = deepcopy(original)
    if result.get("customSections"):
        raise ValueError("Custom sections need manual review")
    relevant = set(words(job)) - COMMON

    def exact(value):
        if isinstance(value, str) and (tokens := words(value)):
            if " " + " ".join(tokens) + " " not in source_text:
                raise ValueError("Extracted wording did not match the PDF")
        elif isinstance(value, list):
            for each in value:
                exact(each)

    for key in ("name", "title", "location", "email", "phone", "linkedin", "github", "website"):
        exact(result.get("personalInfo", {}).get(key))
    if not result.get("personalInfo", {}).get("name"):
        raise ValueError("No name in source")
    exact(result.get("summary"))

    def score(line):
        return len(set(words(line)) & relevant) if isinstance(line, str) else 0

    for section, keys in (
        ("workExperience", ("title", "company", "location", "years", "description")),
        ("education", ("degree", "institution", "years", "description")),
        ("personalProjects", ("name", "role", "years", "description", "website", "github")),
    ):
        for entry in result.get(section, []):
            for key in keys:
                exact(entry.get(key))
            if isinstance(entry.get("description"), list):
                entry["description"] = sorted(entry["description"], key=score, reverse=True)

    extras = result.get("additional", {})
    for key in ("technicalSkills", "languages", "certificationsTraining", "awards"):
        exact(extras.get(key))
    if isinstance(extras.get("technicalSkills"), list):
        extras["technicalSkills"] = sorted(extras["technicalSkills"], key=score, reverse=True)
    return result
