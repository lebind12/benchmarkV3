"""Opt-in forecast writer for the context card."""

import re
from dataclasses import replace
from typing import Mapping
from urllib.parse import urlsplit

from app.preview import information_bundle as bundles, version_manifest as versions
from app.preview.contracts import FixtureIdentity, QualityStatus
from app.preview.discovery import CARABAO_FORMAT_URL
from app.preview.modules import bundle_sections as writer
from app.preview.registry import CONTEXT_FORECAST_WORKFLOW

_FAVOURITES = re.compile(r"우승\s*후보|우승\s*유력|우승\s*가능성", re.IGNORECASE)
_CUP_SCHEDULE = re.compile(
    r"\bkick[ -]?off\b|\b(?:fixture details|fixture schedule|dates? confirmed|schedule confirmed)\b",
    re.IGNORECASE,
)
_CUP_SCHEDULE_CLAIM = re.compile(
    r"킥오프|경기(?:는|가)\s+.*(?:열릴|열린|개최|치러질|치러진)|(?:GMT|UTC)\b|"
    r"(?:^|\D)\d{1,2}월\s*\d{1,2}일[^.]*?(?:예정|확정|변경)",
    re.IGNORECASE,
)
_FIXTURE_WIDGET = re.compile(r"\b(?:next|upcoming)\s+(?:home\s+)?(?:match|fixture)\b", re.I)
_FOLLOWING_FIXTURE = re.compile(r"다음\s+(?:홈\s*)?(?:경기|상대|대진)|이후[^.!?]*(?:만날|맞붙|치르)")
_PROJECTED_ABSENCE = re.compile(
    r"\b(?:could|may|might|(?:is|are)\s+(?:set|expected|likely)\s+to)\b[^.!?]{0,110}"
    r"\b(?:sidelines|miss (?:the|a|out)|(?:be )?out (?:for|of)|(?:be )?unavailable)\b",
    re.IGNORECASE,
)
_CUP_FORMAT_CLAIM = re.compile(r"단판|차전|합산|준결승|연장|승자.{0,15}진출")
_CARDINALS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven")
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh")


def _contains_name(text, names):
    return any(name and name.casefold() in text.casefold() for name in names)


def _scoped_word_numbers(text, quote, team_labels):
    """Handle the English forms we can tie to a club, unit and actual event."""
    words = set()
    for side, names in team_labels:
        for number, ordinal in enumerate(_ORDINALS, 1):
            rank = re.search(rf"\b(.+?)\s+missed the chance\b.*?\b{ordinal} place\b", quote, re.I)
            numbers = re.search(rf"(?<!\d){number}\s*위(?:로)?[^.!?]*기회를\s*놓", text)
            if rank and numbers and _contains_name(text[:numbers.start()], names):
                source_subject = rank.group(1).strip()
                # A dropped duplicate letter in a long one-word club name is an
                # unambiguous match within the two fixture identities.
                aliases = (*side, *(re.sub(r"(.)\1", r"\1", name) for name in side if len(name) >= 7))
                if _contains_name(source_subject, aliases):
                    words.add(str(number))
        for number, cardinal in enumerate(_CARDINALS, 1):
            players = re.search(rf"\bwon\s+\d+[-–]\d+\s+(?:at|against)\s+{cardinal}[- ]man\s+([^.!?]+)", quote, re.I)
            count = re.search(rf"(?<!\d){number}\s*명(?:이|의)?\s*싸운\s*([^.!?]+)", text)
            if players and count and _contains_name(players.group(1), side) and re.search(
                r"이겼|승리를\s*거두|승리했|꺾었|제압했", text,
            ):
                if any(name and count.group(1).casefold().startswith(name.casefold()) for name in names):
                    words.add(str(number))
    return words


def _fixture_team_labels(snapshot, fixture, fixture_names):
    rows = (*snapshot.teams, *snapshot.standings) if snapshot else ()
    labels = []
    for side, team_id in (("home", fixture.home_team_id), ("away", fixture.away_team_id)):
        team = next((row for row in rows if row.get("team_id") == team_id and row.get("name_ko")), {})
        name = next((row.get("name") for row in rows if row.get("team_id") == team_id and row.get("name")), None)
        english = tuple(filter(None, (name, (fixture_names or {}).get(f"{side}_team"))))
        labels.append((english, (*english, team.get("name_ko"), (fixture_names or {}).get(f"{side}_team_ko"))))
    return labels


def prepare_context_snapshot(reader, fixture, snapshot, cutoff):
    """Read results known before kickoff without changing legacy D0."""
    if cutoff >= fixture.kickoff_at:
        return snapshot
    info = reader.competition_info(fixture.league_id)
    competition = info.get("type")
    if competition not in {"League", "Cup"}:
        return snapshot
    teams = {fixture.home_team_id, fixture.away_team_id}
    league_rows = reader.standings_at_cutoff(
        league_id=fixture.league_id, season=fixture.season, cutoff=cutoff
    ) if competition == "League" else ()
    standings = tuple(
        {**row, "updated_at": row["updated_at"].isoformat()} for row in league_rows
        if row.get("team_id") in teams
    )
    neighbor_positions = {
        (row.get("group_name"), row["rank"] + offset)
        for row in standings for offset in (-1, 1)
    }
    neighbors = tuple(
        {**row, "updated_at": row["updated_at"].isoformat()} for row in league_rows
        if row.get("team_id") not in teams and (row.get("group_name"), row["rank"]) in neighbor_positions
    )
    results = tuple(
        {**row, "kickoff_at": row["kickoff_at"].isoformat(),
         "updated_at": row["updated_at"].isoformat()}
        for row in reader.recent_completed_competition_results(
            fixture, cutoff=cutoff, include_knockouts=competition == "Cup",
        )
    )
    display_ids = teams | {row["team_id"] for row in neighbors} | {
        row[f"{side}_team_id"] for row in results for side in ("home", "away")
    }
    display_names = reader.korean_team_names(display_ids)
    standings = tuple({**row, "name_ko": display_names.get(row["team_id"])} for row in standings)
    neighbors = tuple({**row, "name_ko": display_names.get(row["team_id"])} for row in neighbors)
    results = tuple({
        **row, "home_team_ko": display_names.get(row["home_team_id"]),
        "away_team_ko": display_names.get(row["away_team_id"]),
    } for row in results)
    metadata = {**(snapshot.fixture or fixture.to_dict()), "competition_type": competition}
    if competition == "Cup":
        metadata["round"] = reader.fixture_round(fixture.fixture_id, cutoff=cutoff)
        metadata["competition_name"] = info.get("name")
        metadata["competition_country"] = info.get("country_name")
    return replace(
        snapshot, fixture=metadata,
        standings=standings, standings_neighbors=neighbors, recent_matches=results, collected_at=cutoff,
    )


def _is_cup(snapshot):
    return bool(snapshot and (snapshot.fixture or {}).get("competition_type") == "Cup")


def _is_carabao(snapshot):
    if not _is_cup(snapshot):
        return False
    fixture = snapshot.fixture
    return (
        str(fixture.get("competition_country") or "").casefold() == "england"
        and str(fixture.get("competition_name") or "").casefold() in {"league cup", "carabao cup"}
    )


def _competition_format(bundle, evidence):
    snapshot = bundle.db_snapshot
    if not _is_cup(snapshot):
        return None
    round_name = str((snapshot.fixture or {}).get("round") or "").casefold().replace("-", " ")
    stage = (
        ("8강", "준결승", r"quarter[ -]?finals?", r"semi[ -]?finals?")
        if re.fullmatch(r"quarter ?finals?", round_name) else
        ("준결승", "결승", r"semi[ -]?finals?", r"(?:the )?final")
        if re.fullmatch(r"semi ?finals?", round_name) else None
    )
    if stage is None:
        return None
    round_label, next_label, round_pattern, next_pattern = stage
    for key, (passage, source) in evidence.items():
        if source.get("kind") != "article" or not source.get("url"):
            continue
        lowered = passage.casefold().replace("–", "-")
        if (round_label == "8강" and _is_carabao(snapshot) and source["url"] == CARABAO_FORMAT_URL
                and "straight knock-out" in lowered and "semi-finals being played over two legs" in lowered):
            return {
                "text": "카라바오컵 8강은 단판이며, 승자가 준결승에 진출합니다.",
                "source": source, "evidence_id": key, "quote": passage,
            }
        progression = re.compile(
            rf"\b(?:the )?winners? of (?:the |this )?{round_pattern}(?: ties?| matches?)? "
            rf"(?:will |shall )?(?:advance to|progress to|qualify for|reach) (?:the )?{next_pattern}\b",
            re.IGNORECASE,
        ).search(passage)
        if progression:
            return {
                "text": f"이번 {round_label}의 승자는 {next_label}에 진출합니다.",
                "source": source, "evidence_id": key, "quote": progression.group(),
            }
    return None


def competition_format_candidate(snapshot):
    if not _is_carabao(snapshot):
        return None
    from app.preview.discovery import Candidate, GROUP_CONTEXT

    return Candidate(
        "competition-format", CARABAO_FORMAT_URL, CARABAO_FORMAT_URL, "EFL 카라바오컵 대회 방식",
        "official", None, GROUP_CONTEXT,
    )


def _records(bundle, cutoff, kickoff):
    cutoff = min(cutoff, bundle.as_of) if bundle.as_of is not None else cutoff
    capture_cutoff = bundle.article_capture_cutoff_at or cutoff
    evidence = {}
    standings = []
    snapshot = bundle.db_snapshot
    captured = snapshot.collected_at if snapshot else None
    cup = _is_cup(snapshot)
    if snapshot and captured and captured <= cutoff and captured < kickoff:
        fixture = FixtureIdentity.from_dict(bundle.fixture)
        for side, team_id in (("home", fixture.home_team_id), ("away", fixture.away_team_id)):
            team = next((item.get("name") for item in snapshot.teams if item.get("team_id") == team_id), None)
            rank = next((item for item in snapshot.standings if item.get("team_id") == team_id), {})
            if team and isinstance(rank.get("rank"), int) and isinstance(rank.get("points"), int):
                label = f"{team} {rank['rank']}위, 승점 {rank['points']} ({rank.get('played')}경기)"
                reference = {"kind": "standings", "label": label, "as_of": captured.isoformat()}
                standings.append({"side": side, "rank": rank["rank"], "points": rank["points"], "as_of": captured.isoformat()})
                evidence[f"standings-{side}"] = (label, reference)
            matches = [row for row in snapshot.recent_matches if row.get("team_id") == team_id]
            if team and (len(matches) == 3 or (cup and matches)):
                scored = conceded = 0
                results = []
                penalties = []
                for match in matches:
                    is_home = match["home_team_id"] == team_id
                    hg, ag = match["home_goals"], match["away_goals"]
                    scored += hg if is_home else ag
                    conceded += ag if is_home else hg
                    results.append({
                        "date": match["kickoff_at"],
                        "home": match["home_team"], "away": match["away_team"],
                        "home_score": hg, "away_score": ag,
                    })
                    hp, ap = match.get("home_penalties"), match.get("away_penalties")
                    if match.get("status_short") == "PEN" and isinstance(hp, int) and isinstance(ap, int):
                        penalties.append(f"{match['kickoff_at'][:10]} 승부차기 별도 {hp}-{ap} (홈-원정)")
                scope = f"컵 {len(matches)}경기 정규시간" if cup else "리그 3경기"
                label = f"{team} 최근 {scope} {scored}득점 {conceded}실점"
                text = label + ". " + " / ".join(
                    f"{row['date'][:10]} {row['home']} {row['home_score']}-{row['away_score']} {row['away']}"
                    for row in results
                )
                if penalties:
                    text += " / " + " / ".join(penalties)
                evidence[f"recent-{side}"] = (text, {"kind": "results", "label": label, "matches": results})
    if len(standings) == 2:
        labels = [evidence[f"standings-{side}"][0] for side in ("home", "away")]
        for row in snapshot.standings_neighbors:
            labels.append(f"{row['name']} {row['rank']}위, 승점 {row['points']} ({row['played']}경기)")
        combined = " / ".join(labels)
        evidence["standings-comparison"] = (combined, {
            "kind": "standings", "label": combined, "as_of": captured.isoformat(),
        })
    for source in bundle.usable_sources:
        if source.discovery_group != bundles.DISCOVERY_GROUP_CONTEXT or not source.final_url:
            continue
        address = urlsplit(source.final_url)
        if address.path in ("", "/") and not address.query:
            continue
        if (cutoff >= kickoff or not source.captured_at
                or source.captured_at > capture_cutoff or source.captured_at >= kickoff):
            continue
        if any(stamp and (stamp >= kickoff or stamp > cutoff) for stamp in (source.published_at, source.modified_at)):
            continue
        for passage in source.passages:
            if (
                _FIXTURE_WIDGET.search(passage.text) or _PROJECTED_ABSENCE.search(passage.text)
                or (cup and _CUP_SCHEDULE.search(passage.text))
            ):
                continue
            evidence[passage.passage_id] = (
                passage.text,
                {"kind": "article", "label": source.title or source.final_url, "url": source.final_url,
                 "published_at": source.published_at.isoformat() if source.published_at else None},
            )
    return evidence, standings if len(standings) == 2 else []


def _grounded_context(bundle, evidence, standings, cup_format, team_labels):
    snapshot = bundle.db_snapshot
    if not snapshot:
        return []
    context = []
    if standings and "standings-comparison" in evidence:
        for index, row in enumerate(standings):
            team_id = bundle.fixture[f"{row['side']}_team_id"]
            team = next(item for item in snapshot.standings if item["team_id"] == team_id)
            adjacent = [item for item in snapshot.standings_neighbors
                        if item.get("group_name") == team.get("group_name")
                        and abs(item["rank"] - row["rank"]) == 1]
            if not adjacent:
                continue
            other = min(adjacent, key=lambda item: abs(item["points"] - row["points"]))
            label = next((name for name in team_labels[index][1] if name and re.search(r"[가-힣]", name)),
                         team["name"])
            neighbor = other.get("name_ko") or other["name"]
            if other["points"] == row["points"]:
                text = f"순위표에서 바로 이웃한 {label}·{neighbor}의 승점은 같습니다."
            else:
                direction = "위" if other["rank"] < row["rank"] else "아래"
                text = f"{label}의 순위표 바로 {direction}에는 승점 {other['points']}점의 {neighbor}가 있습니다."
            quote, source = evidence["standings-comparison"]
            context.append({"text": text, "source": source, "evidence_id": "standings-comparison", "quote": quote})
        return context
    if not cup_format:
        return []
    for side in ("home", "away"):
        key = f"recent-{side}"
        if key not in evidence:
            continue
        team_id = bundle.fixture[f"{side}_team_id"]
        row = next((item for item in snapshot.recent_matches if item["team_id"] == team_id), None)
        if not row:
            continue
        team_side, other_side = ("home", "away") if row["home_team_id"] == team_id else ("away", "home")
        team = row.get(f"{team_side}_team_ko") or row[f"{team_side}_team"]
        other = row.get(f"{other_side}_team_ko") or row[f"{other_side}_team"]
        scored, conceded = row[f"{team_side}_goals"], row[f"{other_side}_goals"]
        if row.get("status_short") == "PEN":
            penalty, opposing = row.get(f"{team_side}_penalties"), row.get(f"{other_side}_penalties")
            if not isinstance(penalty, int) or not isinstance(opposing, int) or penalty <= opposing:
                continue
            result = "정규시간에 비긴 뒤 승부차기에서 이겼습니다" if scored == conceded else "승부차기에서 이겼습니다"
        elif row.get("status_short") == "FT" and scored > conceded:
            result = "실점 없이 이겼습니다" if conceded == 0 else "정규시간에 이겼습니다"
        else:
            continue
        quote, source = evidence[key]
        context.append({"text": f"{team}의 직전 컵 상대는 {other}였고, {result}.",
                        "source": source, "evidence_id": key, "quote": quote})
    return context


def _claim(raw, evidence):
    if not isinstance(raw, Mapping):
        return None
    key = raw.get("evidence_id")
    if not isinstance(key, str) or key not in evidence:
        return None
    text = raw.get("text")
    quote = raw.get("quote")
    if not isinstance(text, str) or not text.strip() or not isinstance(quote, str):
        return None
    clean_quote = " ".join(quote.split())
    original, source = evidence[key]
    if len(clean_quote) < 6 or clean_quote not in " ".join(original.split()):
        return None
    if _FIXTURE_WIDGET.search(original) or _FOLLOWING_FIXTURE.search(text):
        return None
    if _FAVOURITES.search(text) and any(
        clean_quote in " ".join(sentence.split())
        for sentence in re.findall(r"[^.!?]*[?]", original)
    ):
        return None
    return {"text": text.strip(), "source": source, "evidence_id": key, "quote": clean_quote}


def _lead_context_topic(topic, lead, cup_format):
    if not lead:
        return None
    if cup_format and lead == cup_format:
        return "advancement"
    text = lead["text"]
    source_kind = lead["source"]["kind"]
    if topic == "table_stakes" and source_kind == "standings" and re.search(r"경쟁|잔류|강등|선두|상위권", text):
        return topic
    if source_kind == "article":
        if topic == "reunion" and re.search(r"친정|재회|옛 소속|전 소속|이끌었던", text):
            return topic
        if topic == "rivalry" and re.search(r"더비|라이벌|맞수", text):
            return topic
    return None


def build_context_forecast(*, section_id, bundle, transport, context, budget, session,
                           upstream, fixture_names, resolver, now):
    """Build the new workflow without modifying any legacy writer or approval."""
    fixture = FixtureIdentity.from_dict(bundle.fixture)
    evidence, standings = _records(bundle, now, fixture.kickoff_at)
    cup = _is_cup(bundle.db_snapshot)
    cup_format = _competition_format(bundle, evidence)
    team_labels = _fixture_team_labels(bundle.db_snapshot, fixture, fixture_names)
    background = _grounded_context(bundle, evidence, standings, cup_format, team_labels)
    opening = writer._fixture_values(bundle.to_dict(), fixture_names)
    opening["kickoff_at_line"] = (
        "이번 컵 경기의 날짜·시간과 일정 확정·변경 문구는 쓰지 않는다."
        if cup else f"대상 경기 킥오프는 {opening['kickoff_at']}이다."
    )
    call = None
    diagnostics = []
    if evidence:
        prompt = writer._render(writer.load_prompt("context_forecast.md"), {
            **opening,
            "records": "\n".join(f"[{key}] {text}" for key, (text, _) in evidence.items()),
            "format_note": (
                f"선택 가능한 확인된 대회 형식 [{cup_format['evidence_id']}] {cup_format['text']}"
                if cup_format else ""
            ) + "\n" + "\n".join(
                f"선택 가능한 확인된 경기 배경 [{claim['evidence_id']}] {claim['text']}"
                for claim in background
            ),
        })
        call = writer._call_model(
            section_id=bundles.SECTION_AI_FORECAST, prompt=prompt, context=context,
            transport=transport, budget=budget, session=session, module_id="S1",
            prompt_version=versions.CONTEXT_WRITER_PROMPT, now=now,
            content_check=writer._content_accepts_for(section_id, label="경기 맥락 전망", parse=writer._forecast_parse_or_none),
        )
    else:
        budget.cancel_call(bundles.SECTION_AI_FORECAST)
    parsed = writer._forecast_parse_or_none(call.text) if call else None
    answer = parsed if isinstance(parsed, Mapping) else {}

    cup_missing_reason = None
    if cup and not cup_format:
        cup_missing_reason = "이번 컵 경기의 라운드와 진출 조건을 원문에서 확인하지 못했습니다."
        diagnostics.append(cup_missing_reason)

    def accepted_claim(raw, *, for_context=False):
        claim = _claim(raw, evidence)
        if not claim:
            return None
        if (
            for_context and cup_format and claim["evidence_id"] == cup_format["evidence_id"]
            and re.search(r"단판|승자.{0,15}진출", claim["text"])
        ):
            return cup_format
        if for_context:
            quote = claim["quote"]
            source_kind = claim["source"]["kind"]
            if source_kind == "standings" and ("위" not in quote or "승점" not in quote):
                return None
            if source_kind == "standings" and claim["evidence_id"] == "standings-comparison":
                if quote.count("승점") < 2:
                    return None
            numbers = set(re.findall(r"\d+", claim["text"]))
            quoted_numbers = set(re.findall(r"\d+", quote)) | _scoped_word_numbers(claim["text"], quote, team_labels)
            if "8강" in claim["text"] and re.search(r"quarter[ -]?final|last eight", quote, re.IGNORECASE):
                quoted_numbers.add("8")
            if not numbers.issubset(quoted_numbers):
                return None
            scores = re.findall(r"(?<!\d)(\d+)\s*[-–:]\s*(\d+)(?!\d)", claim["text"])
            if scores and not set(scores).issubset(re.findall(r"(\d+)\s*[-–:]\s*(\d+)", quote)):
                return None
        if claim and cup:
            value = claim["text"]
            if _CUP_SCHEDULE_CLAIM.search(value):
                return None
            if _CUP_FORMAT_CLAIM.search(value):
                return None
            if "승부차기" in value and not (
                re.search(r"지난|직전|이전", value)
                and re.search(r"penalt|승부차기", claim["quote"], re.IGNORECASE)
            ):
                return None
        return claim

    def claims(key, *, for_context=False):
        rows = answer.get(key)
        limit = 4 if for_context else 3
        accepted = [accepted_claim(row, for_context=for_context) for row in rows[:limit]] if isinstance(rows, list) else []
        return list({row["text"]: row for row in accepted if row}.values())

    context_lines = claims("context_claims", for_context=True)
    topic = _lead_context_topic(answer.get("context_topic"), next(iter(context_lines), None), cup_format)
    if cup_format and background:
        lead = context_lines[0] if topic in ("reunion", "rivalry") else cup_format
        if lead != cup_format:
            related = [line for line in context_lines[1:] if line["source"] == lead["source"]][:1]
            context_lines = [lead, *related, cup_format, *background][:4]
        else:
            context_lines = [cup_format, *background]
            topic = "advancement"
    elif len(background) == 2 and (len(context_lines) < 2 or topic != "table_stakes"):
        context_lines = background
        topic = "table_stakes"
    evidence_claims = {
        claim["evidence_id"]: claim for claim in claims("score_evidence_claims")
    }
    reasons = list(evidence_claims.values())
    evidence_numbers = {key: number for number, key in enumerate(evidence_claims, 1)}
    one = accepted_claim(answer.get("one_liner_claim"))

    def normalized(text):
        return "".join(char for char in text.casefold() if char.isalnum())

    used_texts = {normalized(row["text"]) for row in (*context_lines, *reasons)}
    if one and normalized(one["text"]) in used_texts:
        one = None
    if one:
        used_texts.add(normalized(one["text"]))

    outlook = []
    paragraphs = answer.get("outlook_paragraphs")
    for raw in paragraphs[:2] if isinstance(paragraphs, list) else ():
        if not isinstance(raw, Mapping) or not isinstance(raw.get("text"), str):
            continue
        text = raw["text"].strip()
        if cup:
            text = " ".join(
                sentence.strip() for sentence in re.findall(r"[^.!?]+[.!?]?", text)
                if not (_CUP_SCHEDULE_CLAIM.search(sentence) or _CUP_FORMAT_CLAIM.search(sentence)
                        or _FOLLOWING_FIXTURE.search(sentence))
            ).strip()
            if not raw["text"].lstrip().startswith(text):
                text = re.sub(r"^(?:하지만|그러나|반면)[, ]+", "", text)
        refs = raw.get("evidence_ids")
        if not isinstance(refs, list) or not refs or not all(
            isinstance(key, str) and key in evidence_numbers for key in refs
        ):
            continue
        fingerprint = normalized(text)
        if not fingerprint or fingerprint in used_texts:
            continue
        used_texts.add(fingerprint)
        outlook.append({
            "text": text,
            "evidence_numbers": sorted({evidence_numbers[key] for key in refs}),
        })

    score, score_notes = writer._score_of(answer.get("predicted_score") if reasons else None)
    diagnostics.extend(score_notes)
    if answer.get("score_unavailable_reason"):
        diagnostics.append(str(answer["score_unavailable_reason"])[:300])
    if call and not answer:
        diagnostics.append(writer._failure_reason(call, label="경기 맥락 전망"))
    score_text = f"{score['home']}-{score['away']}" if score else None
    limitations = [message for missing, message in (
        (cup_missing_reason, cup_missing_reason),
        (not context_lines and not cup_missing_reason, "확인된 경기 맥락을 확보하지 못했습니다."),
        (not outlook, "근거와 연결된 AI 경기 전망을 작성하지 못했습니다."),
        (not reasons, "예상 스코어를 뒷받침할 근거를 확보하지 못했습니다."),
        (not score_text and reasons, "확인된 근거만으로 예상 스코어를 제시하지 못했습니다."),
    ) if missing]
    reason = " ".join(limitations) or None
    blocks = (
        ("한 줄 프리뷰", [one["text"]] if one else []),
        ("경기의 맥락", [row["text"] for row in context_lines]),
        ("AI 경기 전망", [row["text"] for row in outlook]),
        ("AI 예상 스코어", [score_text] if score_text else []),
        ("예상 스코어 근거", [f"{i}. {row['text']}" for i, row in enumerate(reasons, 1)]),
    )
    body = "\n\n".join(
        f"## {title}\n" + "\n".join(lines) for title, lines in blocks if lines
    )
    sources = {}
    for claim in (*([one] if one else []), *context_lines, *reasons):
        source = claim["source"]
        sources[(source["kind"], source["label"], source.get("url"))] = source
    return writer.SectionDraft(
        section_id=CONTEXT_FORECAST_WORKFLOW, module_id="S1", title="경기 맥락·AI 전망",
        body=body, sources=tuple(sources.values()), structured={
            "forecast": {"score": score_text, "reasoning": [row["text"] for row in outlook]},
            "context_card": {
                "version": "context-card-2", "one_liner": one,
                "context": context_lines, "standings": standings, "reasons": reasons,
                "outlook": outlook, "limitations": limitations, "context_topic": topic,
            },
        },
        prompt_version=versions.CONTEXT_WRITER_PROMPT,
        implementation_version=versions.CONTEXT_WRITER_IMPLEMENTATION,
        quality=QualityStatus.READY if reason is None else QualityStatus.INSUFFICIENT,
        unavailable_reason=reason, diagnostics=tuple(diagnostics), mode=writer._mode_value(transport),
        external_calls=call.attempts if call else 0,
        delivery=writer._delivery(
            section_id=bundles.SECTION_AI_FORECAST, call=call,
            selection=writer._Selection((), (), ()), model_delivered=call is not None,
            prompt_version=versions.CONTEXT_WRITER_PROMPT,
            note="전달 근거: " + ", ".join(evidence),
        ),
    )
