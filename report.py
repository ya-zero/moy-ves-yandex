from datetime import timedelta

DAYS = 300
WEEKS = (DAYS + 6) // 7


def week_dates(start, week):
    offset = (week - 1) * 7
    return start + timedelta(days=offset), start + timedelta(days=min(offset + 6, DAYS - 1))


def weekly_report(start, today, entries):
    result = []
    for week in range(1, WEEKS + 1):
        first, last = week_dates(start, week)
        entry = entries.get(week)
        previous = entries.get(week - 1)
        current = first <= today <= last
        if entry:
            status = "Замер записан"
        elif current:
            status = "Ожидает замера"
        elif today < first:
            status = "Предстоит"
        else:
            status = "Замер пропущен"
        result.append(dict(number=week, first=first, last=last, entry=entry,
                           current=current, editable=first <= today, status=status,
                           delta=entry["weight"] - previous["weight"] if entry and previous else None))
    return result


def weight_text(value, signed=False):
    if value is None:
        return "—"
    whole, fractional = divmod(abs(value), 10)
    sign = "−" if value < 0 else "+" if signed and value > 0 else ""
    return f"{sign}{whole},{fractional} кг"


def chart_data(weeks, goal):
    recorded = [(week["number"], week["entry"]["weight"]) for week in weeks if week["entry"]]
    values = [weight for _, weight in recorded] + [goal]
    bottom, top = min(values) - 5, max(values) + 5

    def y(weight):
        return round(125 - (weight - bottom) / (top - bottom) * 105, 2)

    points = [(18 + (week - 1) * 12, y(weight), week, weight) for week, weight in recorded]
    return points, y(goal)
