"""
Dough Flow dashboard.

Reads the dbt gold models live from Postgres. Runs as the `streamlit` service in
docker-compose: http://<host>:8501
"""

import ast
import base64
import json
import operator
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import escape
from pathlib import Path

import altair as alt
import pandas as pd
import psycopg2
import requests
import streamlit as st

ICON = str(Path(__file__).parent / 'assets' / 'icon.png')
DANCING_ICON = str(Path(__file__).parent / 'assets' / 'icon-dancing.gif')
# The small dancing toast for Ask Dough Bot, as an <img> the browser scales: st.image shrinks a GIF
# wider than its width with Pillow, which keeps only the first frame, so it wouldn't dance
SMALL_DANCING_ICON = ('<img src="data:image/gif;base64,'
                      + base64.b64encode(Path(DANCING_ICON).read_bytes()).decode() + '" width="40" height="40">')
# Browser tab icon: just the toast, no tile, so it reads at 16px
FAVICON = str(Path(__file__).parent / 'assets' / 'favicon.png')

st.set_page_config(page_title='Dough Flow', page_icon=FAVICON, layout='wide')


# Every chart: no gridlines. Keeps Altair's default view size, which charts without a height rely on
@alt.theme.register('dough_flow', enable=True)
def dough_flow_theme():
    return alt.theme.ThemeConfig({'config': {
        'view': {'continuousWidth': 300, 'continuousHeight': 300},
        'axis': {'grid': False},
    }})

# Icon and title sit in the top bar like a site nav: the header goes transparent, the page
# moves up into it (default top padding is 6rem), and the title shrinks to wordmark size
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Fredoka:wght@600&display=swap');
[data-testid="stHeader"] { background: transparent; }
[data-testid="stMainBlockContainer"] { padding-top: 0; }
/* this style block's own (empty) element would otherwise add a row gap above the title */
[data-testid="stElementContainer"]:has(style) { display: none; }
/* wordmark: dark green from the icon's tile; line-height 1 so it centers on the icon */
[data-testid="stMainBlockContainer"] h1 {
    font-family: 'Fredoka', sans-serif; font-weight: 600; font-size: 2rem; color: #2F6B4F;
    padding: 0; line-height: 1;
}
/* title row and tab bar stay pinned while the page scrolls. Sticky goes on their wrappers,
   which are exactly their height (sticky needs a taller parent). They sit below the Deploy
   menu (stHeader) */
[data-testid="stLayoutWrapper"]:has(> .st-key-masthead),
[data-testid="stTabs"] div:has(> [data-baseweb="tab-list"]) {
    position: sticky; z-index: 999;
}
/* content slides under the pinned bars, so they need the app's background. Only stApp paints
   it, so every element from stApp down to the bars inherits it, matching light or dark theme */
[data-testid="stApp"] :has(.st-key-masthead),
[data-testid="stApp"] :has([data-baseweb="tab-list"]) { background-color: inherit; }
/* the bottom padding covers the 1rem row gap below it (the negative margin keeps the layout
   unchanged), so nothing shows between the bars */
[data-testid="stLayoutWrapper"]:has(> .st-key-masthead) {
    top: 0; padding: 0.5rem 0 1rem; margin-bottom: -1rem;
}
/* pinned exactly where the tabs sit at rest (0.5rem padding + 60px icon + 1rem row gap), so they don't shift */
[data-testid="stTabs"] div:has(> [data-baseweb="tab-list"]) {
    top: calc(1.5rem + 60px); box-shadow: 0 1px 0 rgba(49, 51, 63, 0.2);
}
/* the tab underline is a separate element that would scroll away; the box-shadow above replaces it */
[data-testid="stTabs"] [data-baseweb="tab-border"] { display: none; }
/* no link icon beside headings; the ? help icon next to it stays */
[data-testid="stHeaderActionElements"] a[href^="#"] { display: none; }
/* line charts with month_bars: clicking off the lines picks a month (see line_chart) */
.month_targets_voronoi path { cursor: pointer; }
/* html_table(): looks like st.dataframe, plus hover tooltips. Grays mix with the text color so
   they work in light and dark themes */
.dough-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 14px;
    border: 1px solid color-mix(in srgb, currentColor 15%, transparent); border-radius: 0.5rem; }
.dough-table th, .dough-table td { height: 35px; padding: 0 8px; text-align: left; white-space: nowrap;
    border-bottom: 1px solid color-mix(in srgb, currentColor 10%, transparent); }
.dough-table th + th, .dough-table td + td { border-left: 1px solid color-mix(in srgb, currentColor 10%, transparent); }
.dough-table th { font-weight: 400; color: color-mix(in srgb, currentColor 65%, transparent);
    background: color-mix(in srgb, currentColor 3%, transparent); }
.dough-table tbody tr:last-child td { border-bottom: none; }
.dough-table.with-total tbody tr:last-child td { font-weight: 600; }
/* number columns hug their contents so text columns (merchant, category) get the spare width */
.dough-table .num { text-align: right; width: 1%; padding: 0 16px; }
.dough-table .pos { color: #30a46c; }
.dough-table .neg { color: #e5484d; }
.has-tip { position: relative; cursor: help; }
.has-tip.category { text-decoration: underline dotted; text-underline-offset: 3px; }
.has-tip.help { display: inline-flex; align-items: center; justify-content: center; width: 14px; height: 14px;
    margin-left: 6px; border: 1px solid currentColor; border-radius: 50%; font-size: 10px; vertical-align: 1px; }
.tip { visibility: hidden; opacity: 0; transition: opacity 0.1s; position: absolute; top: calc(100% + 6px); left: 0;
    z-index: 1000; width: max-content; max-width: 280px; padding: 6px 10px; border-radius: 6px;
    background: #31333f; color: #fff; font-size: 13px; line-height: 1.4; white-space: normal; text-align: left; }
.tip.right { left: auto; right: 0; }
.has-tip:hover > .tip { visibility: visible; opacity: 1; }
/* tip_heading(): the ? sits mid-title, in regular weight like Streamlit's own help icon */
h3 .has-tip.help { font-weight: 400; opacity: 0.6; margin: 0 6px; }
h3 .has-tip.help:hover { opacity: 1; }
h3 .tip { font-weight: 400; }
</style>
""", unsafe_allow_html=True)

# Categorical palette in fixed order
PALETTE = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6']
OTHER = '#898781'
# the wordmark's green: lines that are one series, or this year against last year (dotted)
BRAND = '#2F6B4F'
# money in and money out: the same green and red as gains and losses in the tables
GREEN, RED = '#30a46c', '#e5484d'
# every chart's plot height, so charts side by side (and across tabs) match
CHART_HEIGHT = 300
# a chart under a filter dropdown, so the pair is as tall as a plain chart: the dropdown's label,
# input and the gap below it take about 84px
FILTERED_CHART_HEIGHT = CHART_HEIGHT - 84
# What each category includes; shown on hover wherever a category name appears
CATEGORY_HELP = {
    'Entertainment': 'Streaming and subscriptions (Netflix, Prime, Apple), concerts, events, gifts, donations',
    'Food & Groceries': "All food spend: groceries (Whole Foods, Trader Joe's, Nijiya), restaurants, bars, cafes, food delivery",
    'Housing & Bills': ('The fairly fixed costs of living: mortgage, property tax, utilities, phone, internet, '
                        'insurance, loan payments, bank and card fees'),
    'Personal Care': 'Doctors, dentists, eye care, pharmacy, gyms and fitness classes, haircuts, beauty',
    'Shopping': 'General retail: clothing, electronics, household goods, furniture, home improvement, online purchases',
    'Transport': 'Rideshare (Uber, Lyft), public transit, gas, parking, car-related expenses',
    'Travel': 'Flights, hotels, travel agencies: trips away from home',
    'Transfers': 'Internal transfers between your own accounts; left out of spend and income totals so nothing is counted twice',
    'Income': 'All inflows: paychecks, reimbursements, interest, any money coming in',
}
# First day of the daily Plaid ingest (dags/ingest_plaid.py)
PLAID_SYNC_START = pd.Timestamp('2026-05-04')


# No spinner: on a cache miss it adds an element above the tabs, which resets them to the first tab
@st.cache_data(ttl=600, show_spinner=False)
def query(sql):
    with psycopg2.connect(
        host=os.environ['DB_HOST'],
        port=os.environ['DB_PORT'],
        dbname=os.environ['DB_NAME'],
        user=os.environ['DB_USER'],
        password=os.environ['DB_PASSWORD'],
    ) as conn:
        return pd.read_sql(sql, conn)


# The demo instance (streamlit-demo in docker-compose) shows the made-up household from
# demo/generate.py. It stops unless its database carries the demo marker, so a wrong setting
# can't put real data on a screen meant for other people
DEMO = os.environ.get('DOUGH_FLOW_DEMO') == '1'
if DEMO and not query("select to_regclass('ops.demo_marker') is not null as marked")['marked'].iloc[0]:
    st.error('Demo mode is on, but this is not the demo database. Nothing is shown.')
    st.stop()

# Local model for the Ask tab: llama-server on the host Mac (~/Library/LaunchAgents/com.billyzou.llama-server.plist).
# Only the real dashboard sets it, so the demo has no Ask tab
LLM_URL = os.environ.get('LLM_URL')
# The model's two tools: SQL on gold to look things up, and a calculator so it never does math in its head
ASK_TOOLS = [
    {'type': 'function', 'function': {
        'name': 'run_sql',
        'description': 'Run one read-only PostgreSQL query on the gold schema. Returns CSV, at most 50 rows, '
                       'so aggregate in SQL rather than fetching raw rows.',
        'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}, 'required': ['query']}}},
    {'type': 'function', 'function': {
        'name': 'calculate',
        'description': 'Evaluate an arithmetic expression: numbers, + - * / % **, parentheses, '
                       'round(), abs(), min(), max(). Use it for every calculation.',
        'parameters': {'type': 'object', 'properties': {'expression': {'type': 'string'}},
                       'required': ['expression']}}},
]
SQL_ROW_LIMIT = 50
# tool rounds before the model has to answer, so a confused model can't loop forever
ASK_MAX_STEPS = 15
# what the column names don't say; the model gets the columns themselves from information_schema
GOLD_NOTES = """\
- transactions: one row per bank or card transaction. amount is signed: money out negative, money in positive. \
spend is the money out as a positive number, for expenses only (null for income and Transfers).
- category_type is 'income' or 'expense'. Transfers (an expense category) moves money between the household's \
own accounts: leave it out of spending and income.
- Categories are broad. To find something inside one (restaurants vs groceries in Food & Groceries, say), look \
at the merchant and description columns first (group by merchant), then filter on the merchants that fit. \
external_category and transaction_type are each bank's own labels and differ from bank to bank: don't filter \
on them.
- monthly_spending and category_trends: total is spend by month and category. monthly_cash_flow: total by month \
for income (positive) and expense (negative), without Transfers.
- category_comparison: this_month and this_year are to date; last_year_month is this month a year ago, whole.
- top_merchants covers the last 28 days.
- subscriptions: active fixed repeating charges, one row each. amount is per charge (see frequency), \
yearly_cost is a year at the current price.
- daily_balances: one row per account per day. net_worth: each active account's latest balance. \
net_worth_contribution is the balance with debts (credit cards) negative.
- holdings: investment positions on each snapshot_date; holdings_history goes further back."""


def crosshair(df, x, series, y, y_format, order, monthly=False):
    # Hover anywhere on the plot: a hairline snaps to the nearest date and one tooltip
    # lists every series there, so the pointer never has to land on a line
    wide = df.pivot_table(index=x, columns=series, values=y, aggfunc='sum').reset_index()
    wide.columns = [str(c) for c in wide.columns]
    hover = alt.selection_point(fields=[x], nearest=True, on='pointerover', clear='pointerout', empty=False)
    rule = alt.Chart(wide).mark_rule(color=OTHER).encode(
        x=f'{x}:T',
        opacity=alt.condition(hover, alt.value(0.8), alt.value(0)),
        tooltip=[alt.Tooltip(f'{x}:T', title='Month' if monthly else 'Date', format='%b %Y' if monthly else '%b %d, %Y')]
                + [alt.Tooltip(field=str(s), type='quantitative', format=y_format) for s in order],
    ).add_params(hover)
    return hover, rule


def spread_labels(values, gap, floor=None, top=None):
    # Positions as close to `values` (ascending) as possible while at least `gap` apart: labels that
    # would overlap form a group centered on the mean of its values, kept within [floor, top]
    def start(total, n):
        s = total / n - (n - 1) * gap / 2
        if top is not None:
            s = min(s, top - (n - 1) * gap)
        return s if floor is None else max(s, floor)

    groups = []  # [sum of values, count]
    for v in values:
        groups.append([v, 1])
        while len(groups) > 1 and start(*groups[-2]) + groups[-2][1] * gap > start(*groups[-1]):
            total, n = groups.pop()
            groups[-1][0] += total
            groups[-1][1] += n
    return [start(*g) + i * gap for g in groups for i in range(g[1])]


def end_labels(ends, x_enc, y, series, color_scale, y_format, gap, top=None, floor=None, show_value=False,
               tooltip=None, cursor=alt.Undefined, label_y=None, value_text=None, value=None):
    # Name each series just past the chart's right edge instead of using a legend, each with a dot
    # in its series color beside it. Labels that would overlap are spread apart around their lines,
    # and a thin connector joins each line's end to its label. label_y: a column of positions already
    # worked out, used instead. value_text: formats the shown value (dollars by default). value: the
    # column shown, when it isn't y.
    ends = ends.sort_values(y).copy()
    ends['label_y'] = ends[label_y] if label_y else spread_labels(ends[y].tolist(), gap, floor, top)
    ends['label_text'] = ends[series].astype(str) + (ends[value or y].map(lambda v: f' · {(value_text or money)(v)}') if show_value else '')
    chart = alt.Chart(ends).encode(x=x_enc, color=alt.Color(f'{series}:N', scale=color_scale, legend=None))
    if tooltip:
        chart = chart.encode(tooltip=tooltip)
    connector = chart.mark_rule(strokeWidth=1, opacity=0.6, x2Offset=14).encode(
        y=alt.Y(f'{y}:Q', title=None, axis=alt.Axis(format=y_format)), y2='label_y:Q',
        x2=alt.X2(x_enc.to_dict()['field']))
    dot = chart.mark_point(filled=True, size=50, opacity=1, xOffset=14, cursor=cursor).encode(
        y=alt.Y('label_y:Q', title=None, axis=alt.Axis(format=y_format)))
    # label text stays neutral; the dot beside it carries the series color
    text = chart.mark_text(align='left', dx=22, fontSize=13, cursor=cursor).encode(
        y=alt.Y('label_y:Q', title=None, axis=alt.Axis(format=y_format)), text='label_text:N', color=alt.value(OTHER))
    return [connector, dot, text]


def hit_points(df, x, y, color, per_segment):
    # Invisible circles along each line, its click and hover area. Lines with few points get extra
    # circles between them so the gaps are covered; each carries its nearest data point's fields
    # (hover_x included), placed at the interpolated position.
    rows = []
    for _, g in df.sort_values(x).groupby(color):
        g = g.reset_index(drop=True)
        for i in range(len(g)):
            rows.append(g.iloc[i].to_dict())
            for k in range(1, per_segment if i + 1 < len(g) else 1):
                t = k / per_segment
                rows.append(g.iloc[i if t < 0.5 else i + 1].to_dict() | {
                    x: g[x][i] + (g[x][i + 1] - g[x][i]) * t, y: g[y][i] + (g[y][i + 1] - g[y][i]) * t})
    return pd.DataFrame(rows)


def line_chart(df, x, y, color, x_format, colors, zero=True, category_help=False, monthly=False, prior=None,
               month_bars=None, dotted=(), notes=None):
    # dotted: series drawn as a dotted line (e.g. a reference line in the same color as another series).
    # category_help: series are categories; hovering a line or its label shows what it includes.
    # prior: column of each point's value a year earlier, drawn dashed for an isolated line.
    # month_bars: rows of (month, name, total, prior) for every category. Clicking off the lines
    # then swaps the lines for that month's bars, in this same chart (Streamlit can't pass a layered
    # chart's clicks back to Python); double-click goes back.
    y_format = '$,.0f'
    color_scale = alt.Scale(domain=list(colors), range=list(colors.values()))
    label_tooltip = alt.value(None)  # otherwise Streamlit shows every field of the label row
    if category_help:
        df = df.assign(includes=df[color].map(CATEGORY_HELP).fillna(''))
        label_tooltip = [alt.Tooltip(f'{color}:N', title='Category'), alt.Tooltip('includes:N', title='Includes')]
    # each point also carries every series' value at its x, so one tooltip can list them all
    wide = df.pivot_table(index=x, columns=color, values=y, aggfunc='sum')
    wide.columns = [f'v_{c}' for c in wide.columns]
    # hover_x: the data point a hover or month click is about (hit_points sit between data points).
    # Text, not a date: Vega-Lite parses a date field only in the layers that encode it as one, so a
    # date key wouldn't match between layers
    df = df.merge(wide.reset_index(), on=x).assign(
        hover_x=lambda d: pd.to_datetime(d[x]).dt.strftime('%Y-%m-%d'),
        hover_label=lambda d: pd.to_datetime(d[x]).dt.strftime('%b %Y' if monthly else '%b %d, %Y'))
    if notes is not None:
        # on the date line, not a row of its own: the tooltip would show an empty Note on every other day
        df['hover_label'] += df[x].map(notes).map(lambda n: f' · {n}' if isinstance(n, str) else '')
    if prior:
        df['prior_plot'] = df[prior].clip(lower=0)
    # just the date and every line's value; descriptions stay on the labels, last year on an isolated line
    hover_tooltip = ([alt.Tooltip('hover_label:N', title='Month' if monthly else 'Date')]
                     + [alt.Tooltip(field=f'v_{s}', type='quantitative', format=y_format, title=str(s)) for s in colors])
    base = alt.Chart(df).encode(
        # monthly: one tick per data month (auto ticks drift off the points and can repeat a month)
        # a year-only format gets one tick per year (otherwise each year repeats on quarterly ticks)
        x=alt.X(f'{x}:T', title=None, axis=alt.Axis(format=x_format,
            tickCount={'interval': 'year', 'step': 1} if x_format == '%Y' else alt.Undefined, values=[
            alt.DateTime(year=d.year, month=d.month, date=1) for d in sorted(df[x].unique())] if monthly else alt.Undefined,
            **month_label_axis(f"month(datum.value) == 0", "timeFormat(datum.value, '%b')", "timeFormat(datum.value, '%Y')",
                               hide_when="length(data('month_store'))" if month_bars is not None else None)
            if monthly else {})),
        y=alt.Y(f'{y}:Q', title=None, scale=alt.Scale(zero=zero), axis=alt.Axis(format=y_format)),
        color=alt.Color(f'{color}:N', title=None, scale=color_scale, legend=None),
    )
    # Hovering anywhere shows a hairline, a dot on each line and one tooltip. Clicking a line or its
    # label shows only that line, Option-click hides it (several can be hidden), double-click brings
    # them all back; hidden lines leave the y scale, so the rest rescale.
    # Vega-Lite doesn't limit a selection's events to its own layers, so each click filter checks what
    # was clicked: line hit points and labels carry the series, the hover area's items don't.
    on_series = f'event.item && event.item.datum && event.item.datum.{color} != null'
    hover = alt.selection_point(name='hover', fields=['hover_x'], nearest=True, on='pointerover',
                                clear='pointerout', empty=False)
    # a nearest selection only listens to its own hover area, which the line hit points cover, so
    # they set the hover through a second selection
    hover_hit = alt.selection_point(name='hover_hit', fields=['hover_x'], clear='pointerout', empty=False,
                                    on='pointerover[event.item && event.item.datum && event.item.datum.hover_x != null]')
    hovered = ("(length(data('hover_store')) && vlSelectionTest('hover_store', datum)) || "
               "(length(data('hover_hit_store')) && vlSelectionTest('hover_hit_store', datum))")
    pick = alt.selection_point(name='pick', fields=[color], on=f'click[!event.altKey && {on_series}]', clear='dblclick')
    drop = alt.selection_point(name='drop', fields=[color], on=f'click[event.altKey && {on_series}]', toggle='true',
                               clear='dblclick', empty=False)
    # written out because pick & ~drop loses drop's empty=False, which hides every line
    not_dropped = {'not': {'param': 'drop', 'empty': False}}
    month_mode = "length(data('month_store'))" if month_bars is not None else 'false'
    shown = {'and': [{'param': 'pick'}, not_dropped, f'!{month_mode}']}
    isolated = "length(data('pick_store'))"
    rule = alt.Chart(df).mark_rule(color=OTHER).encode(
        x=base.encoding.x, opacity=alt.condition(hovered, alt.value(0.8), alt.value(0))).transform_filter(shown)
    line = base.mark_line(strokeWidth=3).encode(strokeDash=alt.StrokeDash(
        f'{color}:N', legend=None,
        scale=alt.Scale(domain=list(colors), range=[[3, 4] if s in dotted else [1, 0] for s in colors]),
    )).transform_filter(shown)
    points = base.mark_point(filled=True, size=60, opacity=1).encode(
        opacity=alt.condition(hovered, alt.value(1), alt.value(0))).transform_filter(shown)
    ends = df[df[x] == df[x].max()].copy()
    ends['iso_y'] = ends[y]
    if prior:
        # isolated, a line's label and its "Prior Year" label can collide: space the pair apart on the
        # axis the isolated chart rescales to (0 up to that category's own max)
        own_max = df.groupby(color)[[y, 'prior_plot']].max().max(axis=1)
        ends['iso_prior_y'] = ends['prior_plot']
        for i, row in ends[ends['prior_plot'].notna()].iterrows():
            pair = sorted([(row[y], 'iso_y'), (row['prior_plot'], 'iso_prior_y')])
            spread = spread_labels([v for v, _ in pair], own_max[row[color]] * 0.06, floor=0)
            for (_, column), v in zip(pair, spread):
                ends.loc[i, column] = v
    floor = df[y].min() if not zero else min(df[y].min(), 0)
    span = df[y].max() - floor
    labels = [layer.transform_filter(shown).transform_filter(f'!{isolated}').add_params(pick, drop) for layer in end_labels(
        ends, base.encoding.x, y, color, color_scale, y_format, gap=span * 0.05, floor=floor, show_value=True,
        tooltip=label_tooltip, cursor='pointer')]
    # an isolated line is labeled at its own value (the nudging above spaced labels for every line),
    # or moved just enough to clear its "Last year" label
    picked_labels = [layer.transform_filter(shown).transform_filter(isolated) for layer in end_labels(
        ends, base.encoding.x, y, color, color_scale, y_format, gap=0, show_value=True, tooltip=label_tooltip,
        label_y='iso_y')]
    prior_layers = []
    if prior:
        # the isolated line's same months a year earlier, dashed, with its own end label. A month of net
        # refunds is drawn at 0 (the tooltip keeps the real value): even hidden, a negative value
        # would stretch the axis below 0
        prior_shown = {'and': [{'param': 'pick', 'empty': False}, not_dropped, f'!{month_mode}']}
        has_prior = f'isValid(datum["{prior}"])'
        prior_ends = ends[ends[prior].notna()].assign(prior_text=lambda d: d[prior].map(lambda v: f'Prior Year · {money(v)}'))
        prior_end = alt.Chart(prior_ends).encode(x=base.encoding.x, y=alt.Y('iso_prior_y:Q'))
        prior_layers = [
            base.mark_line(strokeWidth=2, strokeDash=[6, 4], opacity=0.7).encode(y=alt.Y('prior_plot:Q'))
            .transform_filter(has_prior).transform_filter(prior_shown),
            prior_end.mark_rule(strokeWidth=1, opacity=0.6, x2Offset=14).encode(
                y='prior_plot:Q', y2='iso_prior_y:Q', x2=alt.X2(base.encoding.x.to_dict()['field']),
                color=alt.Color(f'{color}:N', scale=color_scale, legend=None)).transform_filter(prior_shown),
            prior_end.mark_point(filled=True, size=50, opacity=0.7, xOffset=14).encode(
                color=alt.Color(f'{color}:N', scale=color_scale, legend=None)).transform_filter(prior_shown),
            prior_end.mark_text(align='left', dx=22, fontSize=13, color=OTHER).encode(text='prior_text:N')
            .transform_filter(prior_shown),
        ]
    # the hover area: invisible points with a nearest-point area over the whole plot
    targets = base.mark_point(opacity=0).encode(tooltip=hover_tooltip).transform_filter(shown).add_params(hover)
    bar_layers = []
    if month_bars is not None:
        month = alt.selection_point(name='month', fields=['hover_x'], nearest=True, clear='dblclick',
                                    on=f'click[!event.altKey && !({on_series}) && !{month_mode}]')
        targets = targets.add_params(month).properties(name='month_targets')  # named for the pointer cursor CSS
        bar_layers = month_bar_layers(month_bars, df[x].min(), df[x].max(), y_format)
    # each line's click area, on top (at opacity 0 a mark isn't drawn, so it can't be clicked)
    hits = alt.Chart(hit_points(df, x, y, color, max(1, 240 // df[x].nunique()))).mark_circle(
        size=220, opacity=0.001, cursor='pointer').encode(
        x=base.encoding.x, y=base.encoding.y, tooltip=hover_tooltip).transform_filter(shown).add_params(pick, drop, hover_hit)
    # labels sit past the plot's right edge, outside the hover area, so they still get their own clicks.
    # extra right padding: fitting to the container leaves the end of the longest label clipped
    return alt.layer(rule, line, *prior_layers, points, *labels, *picked_labels, *bar_layers, targets, hits).properties(
        padding={'left': 5, 'top': 24 if month_bars is not None else 5, 'bottom': 5, 'right': 16})


def rolling_chart(df, x_format, colors):
    # Trailing 1-year returns (columns of df named in colors), the S&P 500 as the reference in blue
    # dotted (like cost basis on the performance chart), with a 0% line
    series = list(colors)
    df = df.melt('date', series, 'series', 'ret').dropna()
    color_scale = alt.Scale(domain=series, range=list(colors.values()))
    x = alt.X('date:T', title=None, axis=alt.Axis(
        format=x_format, tickCount={'interval': 'year', 'step': 1} if x_format == '%Y' else alt.Undefined))
    lines = alt.Chart(df).mark_line(strokeWidth=3).encode(
        x=x, y=alt.Y('ret:Q', title=None, axis=alt.Axis(format='.0%')),
        color=alt.Color('series:N', scale=color_scale, legend=None),
        strokeDash=alt.StrokeDash('series:N', legend=None, scale=alt.Scale(
            domain=series, range=[[3, 4] if s == 'S&P 500' else [1, 0] for s in series])),
    )
    zero = alt.Chart(pd.DataFrame({'ret': [0]})).mark_rule(color=OTHER, strokeDash=[2, 2]).encode(y='ret:Q')
    _, rule = crosshair(df, 'date', 'series', 'ret', '+.1%', series)
    ends = df[df['date'] == df['date'].max()]
    labels = end_labels(ends, x, 'ret', 'series', color_scale, '.0%', gap=(df['ret'].max() - df['ret'].min()) * 0.1,
                        show_value=True, value_text=lambda v: f'{v:+.1%}')
    # same right padding as line_chart, so the labels past the plot's edge aren't clipped
    return alt.layer(zero, lines, rule, *labels).properties(
        padding={'left': 5, 'top': 5, 'bottom': 5, 'right': 16})


def fresh(container, name, key):
    # Streamlit's chart, updated in place (a new period, filter or data), keeps the datasets of its first
    # render and fails to load the new ones ("Unrecognized data set"), leaving it blank or without axes.
    # It keys a chart by its position, so when key changes, the chart moves between two placeholders and
    # mounts fresh. Both placeholders are written every run, so the old chart is cleared right away rather
    # than left showing beside the new one until the run ends. The chart gets a container of its own, so
    # elements appearing or disappearing above it can't cancel the shift. Returns the placeholder to draw in
    if st.session_state.get(f'{name}_data') != key:
        st.session_state[f'{name}_data'] = key
        st.session_state[f'{name}_version'] = st.session_state.get(f'{name}_version', 0) + 1
    slot = container.container()
    first, second = slot.empty(), slot.empty()
    return second if st.session_state[f'{name}_version'] % 2 else first


def in_period(df, start, period):
    # Rows of a date-indexed frame from start on; 5Y and ALL keep month-ends so years of lines hover quickly
    df = df[df.index >= start] if start is not None else df
    return df[df.index.isin(df.groupby(df.index.to_period('M')).tail(1).index)] if period in ('5Y', 'ALL') else df


RANGES = {'3M': 3, '6M': 6, '1Y': 12, '5Y': 60, 'ALL': None}
VALUE_HELP = 'What the holdings were worth each day.'
COST_BASIS_HELP = 'What was paid for the investments, as the bank or brokerage reports it.'


def tip_heading(col, parts):
    # A subheader with a ? after any part, unlike st.subheader's one at the end: parts are
    # (text, help or None)
    html = ''.join(escape(text) + (f'<span class="has-tip help">?<span class="tip">{escape(help)}</span></span>'
                                   if help else '') for text, help in parts)
    col.markdown(f'### {html}', unsafe_allow_html=True)


def holding_filters(history, latest, prefix):
    # Ticker, account and holding type pickers (largest first) and a period, in one row
    ticker_col, account_col, type_col, range_col = st.columns([2, 2, 2, 1.7], vertical_alignment='bottom')
    by_value = lambda column: list(latest.groupby(column)['value'].sum().sort_values(ascending=False).index)
    filters = (
        ticker_col.multiselect('Ticker', by_value('ticker'), placeholder='All', key=f'{prefix}_ticker'),
        account_col.multiselect('Account', by_value('account'), placeholder='All', key=f'{prefix}_account'),
        type_col.multiselect('Holding type', sorted(history['security_type'].unique()), placeholder='All',
                             key=f'{prefix}_type'),
    )
    period = range_col.segmented_control('Period', list(RANGES), default='1Y', label_visibility='hidden',
                                         key=f'{prefix}_period') or '1Y'
    return filters, period


def select_holdings(history, latest, filters):
    # History rows of the holdings matching (tickers, accounts, types), an empty list meaning all, each
    # with its first_seen date. Summing holdings with and without a cost basis would put value and cost
    # basis on different holdings, so a mixed selection keeps only those with one. Returns (rows,
    # whether any were left out)
    tickers, accounts, types = filters
    rows = history[history['ticker'].isin(tickers or history['ticker'])
                   & history['account'].isin(accounts or history['account'])
                   & history['security_type'].isin(types or history['security_type'])]
    has_basis = rows['holding'].isin(latest.loc[latest['cost_basis'].notna(), 'holding'])
    mixed = has_basis.any() and not has_basis.all()
    if mixed:
        rows = rows[has_basis]
    return rows.assign(first_seen=rows.groupby('holding')['date'].transform('min')), mixed


def period_start(end_date, period):
    return end_date - pd.DateOffset(months=RANGES[period]) if RANGES[period] else None


def performance_panel(container, rows, period, end_date, name, help=None):
    # Headline (gain, put in, time-weighted %) and value vs cost basis chart for rows over the period
    if rows.empty:
        container.info('No holdings match these filters.')
        return
    start = period_start(end_date, period)
    # a period that starts before the selection's history begins counts from nothing held
    from_start = start is None or rows['date'].min() >= start
    if start is not None:
        rows = rows[rows['date'] >= start]
    perf = rows.groupby('date', as_index=False)[['value', 'cost_basis']].sum(min_count=1)
    has_basis = perf['cost_basis'].notna().any()
    # 5Y and ALL span years of daily points, which makes hovering slow: plot each month's (5Y) or
    # quarter's (ALL) last day, plus the first. The headline still uses every day
    points = perf
    if period in ('5Y', 'ALL'):
        step = perf['date'].dt.to_period('M' if period == '5Y' else 'Q')
        points = perf[perf['date'].isin(perf.groupby(step)['date'].max()) | (perf['date'] == perf['date'].min())]
    lines = points.melt('date', ['value', 'cost_basis'] if has_basis else ['value'], 'series', 'amount').dropna()
    lines['series'] = lines['series'].map({'value': 'Value', 'cost_basis': 'Cost basis'})

    now = perf.iloc[-1]
    dates = f"{perf['date'].min():%b %d, %Y} – {perf['date'].max():%b %d, %Y}"
    if has_basis:
        start_value, put_in, change, twr = period_performance(rows, from_start)
        pct = f' ({twr:+.1%})' if twr is not None else ''
        container.markdown(escape_dollars(
            f"**{money(now['value'])}** on {money(put_in)} put in: "
            f":{'green' if change >= 0 else 'red'}[{money(change, sign=True)}{pct}] · {dates}"), help=help)
    elif from_start:
        container.markdown(escape_dollars(f"**{money(now['value'])}**. No cost basis reported, so no gain to show."))
    else:
        start_value = perf['value'].iloc[0]
        change = now['value'] - start_value
        container.markdown(escape_dollars(
            f"**{money(now['value'])}**: {money(change, sign=True)} ({change / start_value:+.1%}) · {dates}. "
            "No cost basis reported, so this includes money added."))
    x_format = '%Y' if period in ('5Y', 'ALL') else '%b %d' if period == '3M' else '%b %Y'
    fresh(container, name, (period, len(perf), float(perf['value'].sum()), float(perf['cost_basis'].sum()))).altair_chart(
        line_chart(lines, 'date', 'amount', 'series', x_format,
                   {'Value': BRAND, **({'Cost basis': BRAND} if has_basis else {})}, zero=False,
                   dotted=['Cost basis'])
        .properties(height=CHART_HEIGHT),
        use_container_width=True,
    )


def rolling_panel(container, rows, period, end_date, spy_rolling, name):
    # Rows' trailing 1-year time-weighted return as of each day in the period, against the S&P 500's
    growth = daily_returns(daily_flows(rows, True)[0]) if len(rows) else pd.Series(dtype=float)
    rolling = rolling_year(growth) if len(growth) else growth
    df = in_period(pd.concat([rolling.rename('Holdings'), spy_rolling.rename('S&P 500')], axis=1).reindex(rolling.index),
                   period_start(end_date, period), period)
    if df.empty:
        container.caption('Needs a year of history for these holdings.')
        return
    x_format = '%Y' if period in ('5Y', 'ALL') else '%b %d' if period == '3M' else '%b %Y'
    fresh(container, name, (period, len(rows), float(rows['value'].sum()))).altair_chart(
        rolling_chart(df.rename_axis('date').reset_index(), x_format, {'Holdings': BRAND, 'S&P 500': BRAND})
        .properties(height=CHART_HEIGHT), use_container_width=True)


def month_bar_layers(bars, start, end, y_format):
    # One month's categories as bars across the line chart's own axes: each bar gets a slot of the
    # date range (x is still the month scale) and its height in the same $ scale. Shown only while
    # 'month' is selected.
    bars = bars.sort_values(['month', 'total'], ascending=[True, False]).copy()
    bars['i'] = bars.groupby('month').cumcount()
    slot = (end - start) / bars.groupby('month')['name'].transform('count')
    bars['x0'] = start + slot * (bars['i'] + 0.15)
    bars['x1'] = start + slot * (bars['i'] + 0.85)
    bars['xc'] = start + slot * (bars['i'] + 0.5)
    bars['hover_x'] = bars['month'].dt.strftime('%Y-%m-%d')  # matches line_chart's hover_x
    bars['value'] = bars['total'].map(money)
    bars['total_plot'] = bars['total'].clip(lower=0)
    bars['prior_plot'] = bars['prior'].clip(lower=0)
    bars['includes'] = bars['name'].map(CATEGORY_HELP).fillna('')
    selected = {'param': 'month', 'empty': False}
    tooltip = [alt.Tooltip('name:N', title='Category'), alt.Tooltip('includes:N', title='Includes'),
               alt.Tooltip('total:Q', title='Spend', format=y_format),
               alt.Tooltip('prior:Q', title='Prior Year', format=y_format)]
    chart = alt.Chart(bars).transform_filter(selected)
    # history starts Jan 2025, so earlier months have no prior year to draw
    has_prior = bars.groupby('month')['prior'].apply(lambda p: p.notna().any())
    titles = alt.Chart(bars.drop_duplicates('month').assign(
        title=lambda d: d['month'].dt.strftime('%B %Y') + ' · double-click to go back',
        has_prior=lambda d: d['month'].map(has_prior))).transform_filter(selected)
    return [
        # one color for every bar, so the grey prior-year line shows on all of them
        chart.mark_bar(cornerRadius=3, color=PALETTE[0]).encode(x='x0:T', x2='x1:T', y='total_plot:Q', y2=alt.datum(0),
                                                                tooltip=tooltip),
        # last year's spend in the same month, a grey line across the bar
        chart.mark_rule(strokeWidth=3, color=OTHER).encode(x='x0:T', x2='x1:T', y='prior_plot:Q', tooltip=tooltip)
        .transform_filter('isValid(datum.prior)'),
        chart.mark_text(dy=-8, fontSize=13, color=OTHER).encode(x='xc:T', y='total_plot:Q', text='value:N'),
        chart.mark_text(dy=14, fontSize=12, color=OTHER).encode(x='xc:T', y=alt.datum(0), text='name:N'),
        titles.mark_text(align='left', fontSize=14, fontWeight='bold').encode(
            x=alt.value(0), y=alt.value(-14), text='title:N'),
        # legend for the grey line, top right (or a note when that month has no prior year)
        titles.mark_rule(strokeWidth=3, color=OTHER).encode(
            x=alt.value({'expr': 'width - 100'}), x2=alt.value({'expr': 'width - 76'}), y=alt.value(-14))
        .transform_filter('datum.has_prior'),
        titles.mark_text(align='left', fontSize=13, color=OTHER, text='Prior Year').encode(
            x=alt.value({'expr': 'width - 68'}), y=alt.value(-14)).transform_filter('datum.has_prior'),
        titles.mark_text(align='right', fontSize=13, color=OTHER, text='No Prior Year data for this month').encode(
            x=alt.value({'expr': 'width'}), y=alt.value(-14)).transform_filter('!datum.has_prior'),
    ]


def stack_midpoints(df, series, value, rank):
    # Middle of each series' band in a stacked chart (lowest rank at the bottom)
    df = df.sort_values(rank).copy()
    df['mid'] = df[value].cumsum() - df[value] / 2
    return df


def money_table(df, columns, sort_by, help=None, total=True):
    df = df[list(columns)].sort_values(sort_by, ascending=False)
    if total:
        totals = df.drop(columns=df.columns[0]).sum().to_frame().T
        totals.insert(0, df.columns[0], 'Total')
        df = pd.concat([df, totals], ignore_index=True)
    df = df.rename(columns=columns)
    html_table(df, {c: '${:,.0f}' for c in df.columns[1:]}, help=help, total=total)


def html_table(df, formats=None, help=None, colored=(), total=False, inverse=()):
    # A static table like st.dataframe, which can't show tooltips: a ? on headers listed in
    # `help`, and each category name in a Category column shows what it includes. A format is a
    # format string or a function; missing values show blank. `colored` columns are green/red by sign;
    # `inverse` columns are the other way round (red when positive, e.g. spending more).
    # `total`: the last row is a total, shown bold.
    formats, help = formats or {}, help or {}
    numeric = {c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])}

    def tip(text, right=False):
        return f'<span class="tip{" right" if right else ""}">{escape(text)}</span>'

    head = ''.join(
        f'<th class="{"num" if c in numeric else ""}">{escape(c)}'
        + (f'<span class="has-tip help">?{tip(help[c], right=c in numeric)}</span>' if c in help else '')
        + '</th>'
        for c in df.columns)
    rows = ''
    for row in df.to_dict('records'):
        cells = ''
        for c in df.columns:
            f = formats.get(c, str)
            text = '' if pd.isna(row[c]) else escape(f(row[c]) if callable(f) else f.format(row[c]))
            if c == 'Category' and row[c] in CATEGORY_HELP:
                text = f'<span class="has-tip category">{text}{tip(CATEGORY_HELP[row[c]])}</span>'
            sign = 'pos' if c in colored and row[c] > 0 else 'neg' if c in colored and row[c] < 0 else ''
            sign = 'neg' if c in inverse and row[c] > 0 else 'pos' if c in inverse and row[c] < 0 else sign
            cells += f'<td class="{"num" if c in numeric else ""} {sign}">{text}</td>'
        rows += f'<tr>{cells}</tr>'
    st.html(f'<table class="dough-table{" with-total" if total else ""}"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>')


def money(x, sign=False):
    prefix = '-' if x < 0 else '+' if sign else ''
    return f'{prefix}${abs(x):,.0f}'


def period_performance(rows, from_start):
    # Gain and time-weighted return over a period, from rows of (holding, date, quantity, price,
    # value, cost_basis, source, first_seen), one per holding per day.
    # The gain is against what was paid. Money added or taken out (flows) isn't gain:
    # - a holding held the day before: its change in cost basis
    # - a holding appearing: a first purchase (its first rebuilt day, or any first day when the
    #   period covers all history) at cost; otherwise it arrives at its market value
    # - a holding disappearing: taken out at its last value
    # The return is the assets' market performance: it chains each day's (value - flows) / previous
    # value, with shares added or sold counted at that day's price, so neither deposit timing nor a
    # purchase discount (an ESPP buys below market) moves it. Reinvested dividends arrive as new
    # shares, so it's a price return. Returns (starting value, money in play, gain, return or None).
    daily, start_value = daily_flows(rows, from_start)
    put_in = start_value + daily['flow'].sum()
    gain = daily['value'].iloc[-1] - put_in
    returns = daily_returns(daily)
    return start_value, put_in, gain, returns.prod() - 1 if len(returns) else None


def daily_flows(rows, from_start):
    # Each day's total value and flows (see period_performance), plus the value held at the start
    rows = rows.sort_values(['holding', 'date'])
    start, end = rows['date'].min(), rows['date'].max()
    first_row = rows.groupby('holding').cumcount() == 0
    at_start = first_row & (rows['date'] == start) & (not from_start)
    purchase = (rows['date'] == rows['first_seen']) & ((rows['source'] == 'reconstructed') | from_start)
    entry = rows['cost_basis'].where(purchase, rows['value'])
    flow = (rows['cost_basis'] - rows.groupby('holding')['cost_basis'].shift()).where(~first_row, entry.where(~at_start, 0))
    market_flow = ((rows['quantity'] - rows.groupby('holding')['quantity'].shift()) * rows['price']).where(
        ~first_row, rows['value'].where(~at_start, 0))
    daily = rows.assign(flow=flow, market_flow=market_flow).groupby('date')[['value', 'flow', 'market_flow']].sum()
    exits = rows.groupby('holding').tail(1)
    exits = exits[exits['date'] < end]
    for date, value in zip(exits['date'], exits['value']):
        daily.loc[daily.index[daily.index > date][0], ['flow', 'market_flow']] -= value
    return daily, rows.loc[at_start, 'value'].sum()


def daily_returns(daily):
    # Each day's growth factor from market moves alone (1.01 = +1%), from daily_flows
    prev = daily['value'].shift()
    return ((daily['value'] - daily['market_flow']) / prev)[prev > 0]


def market_moves(rows):
    # Each holding row's gain or loss from price moves since the holding's previous row: the shares
    # held then times the price change, so shares bought or sold aren't counted (like daily_returns)
    rows = rows.sort_values(['holding', 'date'])
    held = rows.groupby('holding')
    return rows.assign(market=(held['quantity'].shift() * (rows['price'] - held['price'].shift())).fillna(0))


def rolling_year(growth):
    # Trailing 1-year return as of each day, from daily growth factors
    index = growth.cumprod()
    year_ago = index.shift(365, freq='D').reindex(index.index)
    return (index / year_ago - 1).dropna()


def escape_dollars(text):
    # Streamlit markdown reads text between two dollar signs as math
    return text.replace('$', r'\$')


def run_sql(sql):
    """The Ask tab's run_sql tool. Runs as llm_reader (sql/migrations/007_llm_reader.sql), which can only
    read gold, in a read-only session capped at 10s. Errors go back to the model so it can fix its query"""
    try:
        with closing(psycopg2.connect(
            host=os.environ['DB_HOST'],
            port=os.environ['DB_PORT'],
            dbname=os.environ['DB_NAME'],
            user='llm_reader',
            password=os.environ['LLM_DB_PASSWORD'],
            options='-c default_transaction_read_only=on -c statement_timeout=10s',
        )) as conn, conn.cursor() as cur:
            cur.execute(sql)
            if cur.description is None:
                return 'The statement returned no rows.'
            rows = cur.fetchmany(SQL_ROW_LIMIT + 1)
            result = pd.DataFrame(rows[:SQL_ROW_LIMIT], columns=[c.name for c in cur.description])
    except psycopg2.Error as e:
        return f'Error: {e}'
    note = f'\n(First {SQL_ROW_LIMIT} rows only: aggregate in SQL instead.)' if len(rows) > SQL_ROW_LIMIT else ''
    return (result.to_csv(index=False) if len(result) else 'No rows.') + note


CALC_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
                  ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
CALC_FUNCTIONS = {'round': round, 'abs': abs, 'min': min, 'max': max}


def calculate(expression):
    """The Ask tab's calculate tool. Walks the parsed expression and allows only numbers, arithmetic and
    CALC_FUNCTIONS: never eval, so the model can't run code"""
    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in CALC_OPERATORS:
            left, right = value(node.left), value(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError('exponent too large')
            return CALC_OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in CALC_OPERATORS:
            return CALC_OPERATORS[type(node.op)](value(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in CALC_FUNCTIONS \
                and not node.keywords:
            return CALC_FUNCTIONS[node.func.id](*map(value, node.args))
        raise ValueError(f'not allowed: {ast.unparse(node)}')

    try:
        return str(value(ast.parse(expression, mode='eval').body))
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError) as e:
        return f'Error: {e}'


def log_ask_run(seconds, steps, success):
    """Records how long a question took in ops.ask_runs (timing only), for the "usually ~Xs" estimate"""
    with closing(psycopg2.connect(
        host=os.environ['DB_HOST'],
        port=os.environ['DB_PORT'],
        dbname=os.environ['DB_NAME'],
        user=os.environ['DB_USER'],
        password=os.environ['DB_PASSWORD'],
    )) as conn:
        with conn, conn.cursor() as cur:
            cur.execute('insert into ops.ask_runs (seconds, steps, success) values (%s, %s, %s)',
                        (round(seconds, 1), steps, success))


def ask_system_prompt():
    """The Ask tab's instructions, with today's date and every gold table's columns"""
    today = query('select current_date as today')['today'].iloc[0]
    tables = query("select table_name, string_agg(column_name || ' ' || data_type, ', ' order by ordinal_position) "
                   "as columns from information_schema.columns where table_schema = 'gold' "
                   "group by table_name order by table_name")
    days_in_month = pd.Timestamp(today).days_in_month
    return ('You are a personal finance analyst for one household, answering from its PostgreSQL database. '
            f"Today is {today:%A, %B %-d, %Y}; the database's current_date is the same. This month is only "
            f'{today.day} of {days_in_month} days in, so before comparing this month with a whole month, scale '
            'it up or say it is partial. Look things up with run_sql and do every calculation with calculate, '
            'never in your head. If the data cannot answer the question, say so rather than guess. Answer '
            'briefly, in USD, and quote the numbers you used.\n\n'
            'Tables:\n' + '\n'.join(f'gold.{t.table_name}({t.columns})' for t in tables.itertuples())
            + '\n\nNotes:\n' + GOLD_NOTES + '\n\nCategories (category_name):\n'
            + '\n'.join(f'- {name}: {help}' for name, help in CATEGORY_HELP.items()))


def ask_llm(messages, on_step):
    """Runs the model with its tools until it answers, and returns the answer. Each tool call is
    passed to on_step(tool, input, output) as it happens, so the page can show the work"""
    messages = list(messages)
    for _ in range(ASK_MAX_STEPS):
        response = requests.post(f'{LLM_URL}/v1/chat/completions', json={'messages': messages, 'tools': ASK_TOOLS},
                                 timeout=300)
        response.raise_for_status()
        message = response.json()['choices'][0]['message']
        if not message.get('tool_calls'):
            return message.get('content') or ''
        messages.append(message)
        for call in message['tool_calls']:
            name = call['function']['name']
            try:
                args = json.loads(call['function']['arguments'])
                tool_input = args['query'] if name == 'run_sql' else args['expression']
                output = run_sql(tool_input) if name == 'run_sql' else calculate(tool_input)
            except (ValueError, KeyError, TypeError) as e:
                tool_input, output = call['function']['arguments'], f'Error: bad tool call ({e})'
            on_step(name, tool_input, output)
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': output})
    return f'I could not finish within {ASK_MAX_STEPS} steps. Try a narrower question.'


def table_height(df):
    # Tall enough to show every row (35px rows + header) so the table never scrolls
    return (len(df) + 1) * 35 + 3


def month_label_axis(is_january, month_name, year, hide_when=None):
    # Axis settings that label every month by name, with the year on a second line under the first
    # month and each January: 'Nov 2025' on every tick doesn't fit 12 months in a half-width chart.
    # The arguments are Vega expressions on the axis label's datum.
    label = f"[{month_name}, ({is_january} || datum.index == 0) ? {year} : '']"
    if hide_when:
        label = f"{hide_when} ? '' : {label}"
    return {'labelExpr': label, 'labelOverlap': False}


def month_axis(df):
    # Label months as text so each bar sits under its own month name
    df['label'] = df['month'].map(lambda m: m.strftime('%b %Y'))
    return alt.X('label:O', title=None, sort=sorted(df['label'].unique(), key=lambda l: pd.to_datetime(l)),
                 axis=alt.Axis(labelAngle=0, **month_label_axis(
                     "split(datum.value, ' ')[0] == 'Jan'", "split(datum.value, ' ')[0]", "split(datum.value, ' ')[1]")))


with st.container(horizontal=True, vertical_alignment='center', key='masthead'):
    st.image(ICON, width=60)
    # content width, so the demo badge sits beside the title rather than under the toolbar at the far right
    st.title('Dough Flow', width='content')
    if DEMO:
        st.badge('Demo data', icon=':material/visibility:', color='orange')

categories = query('select * from gold.category_comparison')
net_worth_tab, holdings_tab, this_month_tab, this_year_tab, transactions_tab, fire_tab, *ask_tab, appendix_tab = st.tabs(
    ['Net Worth', 'Investments', 'This Month', 'This Year', 'Transactions', 'FIRE (WIP)']
    + (['Ask Dough Bot'] if LLM_URL else []) + ['Appendix'])

# ---------- This Month: am I on track? ----------
with this_month_tab:
    mtd = query('select date, this_month, this_month_discretionary, '
                'prior_year_month_discretionary, avg_monthly_discretionary from gold.daily_cumulative_mtd')
    # Typical month pace: the 12-mo avg discretionary month spread evenly over its days. The chart's
    # line and the "vs typical month pace" delta both use it, so they agree
    days_in_month = pd.Timestamp(mtd['date'].iloc[-1]).days_in_month
    mtd['usual_pace'] = mtd['avg_monthly_discretionary'] * pd.to_datetime(mtd['date']).dt.day / days_in_month
    today = mtd.iloc[-1]
    pace = today['usual_pace']
    syncs = query("""
        select distinct on (enrollment) enrollment, started_at, success, error_message
        from ops.pipeline_runs
        order by enrollment, started_at desc
    """)

    total, discretionary, typical, prior = st.columns(4)
    # a metric takes one delta, so the box is a bordered container: the metric on the left and
    # both comparisons as badges stacked on the right. Spending less is good: down is green
    def spend_badge(diff, versus):
        st.badge(f'{money(diff, sign=True)} vs {versus}', color='red' if diff > 0 else 'green',
                 icon=':material/arrow_upward:' if diff > 0 else ':material/arrow_downward:')

    with discretionary.container(border=True, height='stretch', horizontal=True, vertical_alignment='center'):
        st.metric('Discretionary spend', money(today['this_month_discretionary']), width='content',
                  help=f'Everything except Housing & Bills. Typical month pace by today is {money(pace)}: the '
                       '12-mo avg discretionary month spread evenly across the month. Prior year is the same '
                       'days of this month last year')
        with st.container(gap=None, horizontal_alignment='right'):
            spend_badge(today['this_month_discretionary'] - pace, 'typical month')
            spend_badge(today['this_month_discretionary'] - today['prior_year_month_discretionary'], 'prior year')
    total.metric('Total spend', money(today['this_month']), border=True, height='stretch',
                 help='Every category, including Housing & Bills')
    typical.metric('Typical month discretionary spend', money(today['avg_monthly_discretionary']),
                   help='Average discretionary spend (everything except Housing & Bills) over the last 12 full months',
                   border=True, height='stretch')
    # the whole month, like the Prior Year column in the table below
    prior_discretionary = categories.loc[categories['category_name'] != 'Housing & Bills', 'last_year_month'].sum()
    prior.metric('Prior year discretionary spend', money(prior_discretionary), border=True, height='stretch',
                 help='The whole of this month one year ago, everything except Housing & Bills')

    failed = syncs[~syncs['success']]
    for _, run in failed.iterrows():
        st.warning(f'Latest {run["enrollment"]} sync failed on {run["started_at"]:%b %d}: {run["error_message"]}')

    left, right = st.columns(2)

    with left:
        st.subheader('MTD Discretionary Spend', help='Everything except Housing & Bills (mortgage, utilities, '
                     'insurance and other fairly fixed costs), so it shows the spending you control.\n\n'
                     'Typical Month Pace is the average discretionary month (last 12 fully completed months) '
                     'spread evenly across its days, so it ends at the typical monthly total.')
        mtd_lines = mtd[['date', 'this_month_discretionary', 'prior_year_month_discretionary', 'usual_pace']].rename(columns={
            'this_month_discretionary': 'This Month', 'prior_year_month_discretionary': 'Prior Year Pace',
            'usual_pace': 'Typical Month Pace',
        }).melt('date', var_name='series', value_name='spend')
        st.altair_chart(
            line_chart(mtd_lines, 'date', 'spend', 'series', '%b %d',
                       {'This Month': BRAND, 'Prior Year Pace': OTHER, 'Typical Month Pace': BRAND},
                       dotted=['Typical Month Pace', 'Prior Year Pace']).properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

    with right:
        st.subheader('MTD Spend by Category')
        money_table(categories, {
            'category_name': 'Category', 'this_month': 'This Month',
            'last_year_month': 'Prior Year', 'monthly_avg_12mo': '12-mo Avg',
        }, 'this_month', help={'Prior Year': 'The whole of this month, one year ago',
                               '12-mo Avg': 'Average month over the last 12 fully completed months'})

    st.subheader('Top Merchants', help='Last 28 days')
    merchants = query('select merchant, total_spent, transaction_count, share_of_spend from gold.top_merchants order by total_spent desc')
    merchants.insert(0, 'rank', range(1, len(merchants) + 1))
    merchants = merchants.rename(columns={'rank': 'Rank', 'merchant': 'Merchant', 'total_spent': 'Total', 'transaction_count': 'Transactions', 'share_of_spend': '% of Spend'})
    # 10 at a time; the arrows on either side page through the rest
    last_page = max(0, (len(merchants) - 1) // 10)
    page = min(st.session_state.get('merchant_page', 0), last_page)
    prev_col, table_col, next_col = st.columns([1, 30, 1], vertical_alignment='center')
    prev_col.button(':material/chevron_left:', key='merchants_prev', disabled=page == 0,
                    on_click=lambda: st.session_state.update(merchant_page=page - 1))
    next_col.button(':material/chevron_right:', key='merchants_next', disabled=page == last_page,
                    on_click=lambda: st.session_state.update(merchant_page=page + 1))
    shown = merchants.iloc[page * 10:(page + 1) * 10]
    with table_col:
        html_table(shown, {'Total': '${:,.2f}', '% of Spend': '{:.1%}'},
                   help={'% of Spend': 'Share of all spending in the last 28 days, including charges with no merchant'})
    table_col.caption(f'{page * 10 + 1}–{page * 10 + len(shown)} of {len(merchants)}')

# ---------- Transactions: what's behind the numbers? ----------
with transactions_tab:
    txns = query("""
        select
            transaction_date,
            coalesce(merchant, '')                     as merchant,
            coalesce(description, '')                  as description,
            coalesce(category_name, 'Uncategorized')   as category,
            institution || ' · ' || account_name       as account,
            owner,
            amount,
            spend
        from gold.transactions
        order by transaction_date desc, transaction_id desc
    """)

    dates_col, search_col, category_col, account_col = st.columns([1.2, 1.5, 1.5, 1.5])
    month_start = pd.Timestamp(today['date']).replace(day=1).date()
    dates = dates_col.date_input('Dates', value=(month_start, today['date']), format='MM/DD/YYYY')
    # While a range is half-picked the widget returns one date; treat it as a single day
    start, end = (tuple(dates) * 2)[:2]
    search = search_col.text_input('Search', placeholder='Merchant or description')
    category_list = '\n'.join(f'- **{c}**: {h}' for c, h in CATEGORY_HELP.items())
    chosen_categories = category_col.multiselect('Category', sorted(txns['category'].unique()), placeholder='All',
                                                 help=escape_dollars(category_list))
    chosen_accounts = account_col.multiselect('Account', sorted(txns['account'].unique()), placeholder='All')

    shown = txns[txns['transaction_date'].between(start, end)]
    if search:
        shown = shown[shown['merchant'].str.contains(search, case=False, regex=False)
                      | shown['description'].str.contains(search, case=False, regex=False)]
    if chosen_categories:
        shown = shown[shown['category'].isin(chosen_categories)]
    if chosen_accounts:
        shown = shown[shown['account'].isin(chosen_accounts)]

    income = shown.loc[shown['category'] == 'Income', 'amount'].sum()
    st.caption(escape_dollars(f'{len(shown):,} transactions · {money(shown["spend"].sum())} spent (net of refunds) · '
                              f'{money(income)} income'))
    st.dataframe(
        shown,
        hide_index=True,
        height=600,
        column_config={
            'transaction_date': st.column_config.DateColumn('Date', format='MMM D, YYYY'),
            'merchant': 'Merchant',
            'description': 'Description',
            'category': st.column_config.TextColumn(
                'Category', help='\n'.join(f'{c}: {h}' for c, h in CATEGORY_HELP.items())),
            'account': 'Account',
            'owner': 'Owner',
            'amount': st.column_config.NumberColumn('Amount', format='dollar'),
            'spend': None,
        },
    )

    st.subheader('Subscriptions', help=(
        'Charges that repeat at a steady price: 3 or more about a month apart, or 2 or more a year apart. Found '
        'from your transactions, so a new one takes a few charges to show up. Bills that vary every month and loan '
        'payments are left out, and statement credits are not subtracted. One with no charge for 45 days '
        '(380 if yearly) drops off. The filters above do not apply.'))
    subscriptions = query("""
        select merchant, category_name, frequency, amount, yearly_cost, previous_amount, price_changed_on,
               last_charged, account
        from gold.subscriptions
        order by yearly_cost desc, merchant
    """)
    yearly_total = subscriptions['yearly_cost'].sum()
    st.caption(escape_dollars(f'{len(subscriptions)} active · {money(yearly_total / 12)} a month · '
                              f'{money(yearly_total)} a year at current prices'))
    subscriptions['price_change'] = [
        '' if pd.isna(s.previous_amount)
        else f'{"Up" if s.amount > s.previous_amount else "Down"} from ${s.previous_amount:,.2f} '
             f'on {s.price_changed_on:%b %-d, %Y}'
        for s in subscriptions.itertuples()]
    html_table(
        subscriptions.rename(columns={
            'merchant': 'Merchant', 'category_name': 'Category', 'frequency': 'Billed', 'amount': 'Price',
            'yearly_cost': 'Per Year', 'price_change': 'Last Price Change', 'last_charged': 'Last Charged',
            'account': 'Account',
        })[['Merchant', 'Category', 'Billed', 'Price', 'Per Year', 'Last Price Change', 'Last Charged', 'Account']],
        {'Price': '${:,.2f}', 'Per Year': '${:,.0f}', 'Last Charged': '{:%b %-d, %Y}'})

# ---------- This Year: where is the money going over time? ----------
with this_year_tab:
    # last_year runs Jan 1 through the same date last year, so both sides cover the same days
    discretionary_ytd = categories[categories['category_name'] != 'Housing & Bills']
    income_ytd = query("""
        select coalesce(sum(total), 0) as total from gold.monthly_cash_flow
        where category_type = 'income' and month >= date_trunc('year', current_date)
    """)['total'].iloc[0]
    saved_ytd = income_ytd - categories['this_year'].sum()

    def ytd_metric(col, label, this_year, last_year, help):
        col.metric(label, money(this_year), delta=f'{money(this_year - last_year, sign=True)} vs last year',
                   delta_color='inverse', help=help, border=True, height='stretch')

    total_col, discretionary_col, saved_col = st.columns(3)
    ytd_metric(total_col, 'Total spend', categories['this_year'].sum(), categories['last_year'].sum(),
               'Every category this year, including Housing & Bills. Compared with Jan 1 through the same date last year')
    ytd_metric(discretionary_col, 'Discretionary spend', discretionary_ytd['this_year'].sum(),
               discretionary_ytd['last_year'].sum(),
               'Everything except Housing & Bills this year. Compared with Jan 1 through the same date last year')
    saved_col.metric('Saved this year', money(saved_ytd, sign=True),
                     delta=f'{saved_ytd / income_ytd:.0%} of income' if income_ytd else None, delta_color='off',
                     help='Income minus all spending this year. Transfers between your own accounts are left out',
                     border=True, height='stretch')

    # the savings and cash flow row comes first on the page; Cash Flow is filled in further down,
    # once the months it covers are known
    savings_col, cash_col = st.columns(2)
    left, right = st.columns(2)

    with left:
        st.subheader('YTD Cumulative Spend', help='All spending since Jan 1, added up day by day: every category '
                     'including Housing & Bills, net of refunds. Transfers between your own accounts are left out. '
                     "Last year's line covers the same dates a year earlier. Income (dotted green) is this "
                     'year\'s income, added up the same way, to compare spending against.')
        ytd = query("""
            select date, year, category_type, cumulative_total
            from gold.daily_cumulative_ytd
        """)
        years = sorted(ytd['year'].unique(), reverse=True)
        # spend for each year, plus this year's income as its own series
        ytd_lines = pd.concat([
            ytd[ytd['category_type'] == 'expense'].assign(series=lambda d: d['year']),
            ytd[(ytd['category_type'] == 'income') & (ytd['year'] == years[0])].assign(series='Income'),
        ])[['date', 'series', 'cumulative_total']]
        st.altair_chart(
            line_chart(ytd_lines, 'date', 'cumulative_total', 'series', '%b %d',
                       # spend in red, last year dotted; income dotted green
                       dict(zip(years, [RED, RED] + PALETTE[1:])) | {'Income': GREEN},
                       dotted=years[1:2] + ['Income'])
            .properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

    with right:
        st.subheader('YTD Spend by Category')
        ytd_categories = categories.sort_values('this_year', ascending=False)
        ytd_categories = pd.DataFrame({
            'Category': ytd_categories['category_name'], 'This Year': ytd_categories['this_year'],
            'Prior Year': ytd_categories['last_year'],
            'Diff': ytd_categories['this_year'] - ytd_categories['last_year']})
        html_table(ytd_categories, {'This Year': '${:,.0f}', 'Prior Year': '${:,.0f}',
                                    'Diff': lambda x: money(x, sign=True)},
                   help={'Prior Year': 'Last year, Jan 1 through the same date',
                         'Diff': 'This Year minus Prior Year: red is spending more, green is spending less'},
                   inverse=('Diff',))

    trends = query('select month, category_name, total from gold.category_trends')
    # categories in the dropdowns: biggest spend over the last 12 months first
    ranked = trends.groupby('category_name')['total'].sum().sort_values(ascending=False).index.tolist()
    months = sorted(pd.to_datetime(trends['month']).unique())
    a_year_before = [m - pd.DateOffset(years=1) for m in months]

    # every month's spend by category, for prior-year values (category_trends only covers the last 12 months)
    history = query('select month, category_name, total from gold.monthly_spending')
    history['month'] = pd.to_datetime(history['month'])

    def year_over_year(spend_by_month, height=CHART_HEIGHT):
        # this year's months and the same months a year earlier, as This Year and a dotted Prior Year
        frame = pd.concat([
            pd.DataFrame({'month': months, 'series': 'This Year',
                          'total': spend_by_month.reindex(months).fillna(0).values}),
            # history starts Jan 2025, so earlier months have no prior year and are left off
            pd.DataFrame({'month': months, 'series': 'Prior Year',
                          'total': spend_by_month.reindex(a_year_before).values}).dropna(),
        ])
        return line_chart(frame, 'month', 'total', 'series', '%b %Y', {'This Year': RED, 'Prior Year': RED},
                          dotted=['Prior Year'], monthly=True).properties(height=height)

    housing_col, discretionary_col = st.columns(2)
    with housing_col:
        st.subheader('Monthly Housing & Bills', help=CATEGORY_HELP['Housing & Bills'] + '. Prior Year is the same '
                     'month a year earlier (the current month compares a partial month with a full one).')
        housing = history[history['category_name'] == 'Housing & Bills']
        st.altair_chart(year_over_year(housing.groupby('month')['total'].sum()), use_container_width=True)

    with discretionary_col:
        st.subheader('Monthly Discretionary Spend', help='Every category except Housing & Bills, or just the ones '
                     'picked below, added together. Transfers excluded. Prior Year is the same month a year earlier '
                     '(the current month compares a partial month with a full one).')
        discretionary_categories = [c for c in ranked if c != 'Housing & Bills']
        picked = st.multiselect('Categories', discretionary_categories, placeholder='All') or discretionary_categories
        chosen = history[history['category_name'].isin(picked)]
        # a new pick changes the chart's data, so it has to mount fresh (see fresh)
        fresh(st, 'discretionary_trend', tuple(picked)).altair_chart(
            year_over_year(chosen.groupby('month')['total'].sum(), FILTERED_CHART_HEIGHT), use_container_width=True)

    with cash_col:
        st.subheader('Cash Flow', help="Net: income minus spending each month, what was left over to save (green) "
                     "or overspent (red). Split: income (up) and spending (down). Transfers between your own "
                     "accounts are left out of both, so they aren't counted twice.")
        # label collapsed rather than hidden, so no blank space is kept above the toggle
        view = st.segmented_control('View', ['Net', 'Split'], default='Net', label_visibility='collapsed',
                                    key='cash_flow_view') or 'Net'
        cash = query("select month, initcap(category_type) as type, total from gold.monthly_cash_flow")
        cash['month'] = pd.to_datetime(cash['month'])
        by_type = cash.pivot_table(index='month', columns='type', values='total', aggfunc='sum')
        by_type = by_type.reindex(columns=['Income', 'Expense']).fillna(0)
        this_year = by_type.reindex(months).fillna(0)
        flow = pd.DataFrame({'month': months, 'income': this_year['Income'].values,
                             'expense': this_year['Expense'].values})
        flow['net'] = flow['income'] + flow['expense']
        # income up and expense down at the same month, so each month is one column
        cash = pd.concat([flow.assign(type='Income', total=flow['income']),
                          flow.assign(type='Expense', total=flow['expense'])])
        cash_x = month_axis(cash)
        cash_colors = alt.Scale(domain=['Income', 'Expense'], range=[GREEN, RED])
        cash_tooltip = [alt.Tooltip('label:N', title='Month')] + [
            alt.Tooltip(f'{field}:Q', title=title, format='$,.0f') for field, title in (
                ('income', 'Income'), ('expense', 'Expense'), ('net', 'Net'))]
        if view == 'Split':
            bars = alt.Chart(cash).mark_bar(cornerRadius=3).encode(
                x=cash_x, y=alt.Y('total:Q', title=None, axis=alt.Axis(format='$,.0f')),
                color=alt.Color('type:N', title=None, scale=cash_colors, legend=None),
                tooltip=cash_tooltip)
        else:
            bars = alt.Chart(flow).mark_bar(cornerRadius=3).encode(
                x=month_axis(flow), y=alt.Y('net:Q', title=None, axis=alt.Axis(format='$,.0f')),
                color=alt.condition('datum.net >= 0', alt.value(GREEN), alt.value(RED)), tooltip=cash_tooltip)
        # switching views changes the chart's data, so it has to mount fresh (see fresh)
        # the toggle without a label takes ~56px (FILTERED_CHART_HEIGHT allows for a labeled widget), so the
        # chart's bottom lines up with YTD Cumulative Savings beside it
        fresh(st, 'cash_flow', view).altair_chart(bars.properties(height=CHART_HEIGHT - 56),
                                                  use_container_width=True)

    with savings_col:
        st.subheader('YTD Cumulative Savings', help='Income minus all spending since Jan 1, added up day by day. '
                     "Transfers between your own accounts are left out. Last year's line covers the same dates "
                     'a year earlier.')
        ytd_flow = query("""
            select date, year, category_type, cumulative_total
            from gold.daily_cumulative_ytd
        """)
        savings = ytd_flow.pivot_table(index=['date', 'year'], columns='category_type',
                                       values='cumulative_total').reset_index()
        savings['saved'] = savings['income'] - savings['expense']
        savings_years = sorted(savings['year'].unique(), reverse=True)
        st.altair_chart(
            line_chart(savings[['date', 'year', 'saved']], 'date', 'saved', 'year', '%b %d',
                       # last year dotted in this year's color, like YTD Cumulative Spend
                       dict(zip(savings_years, [BRAND, BRAND] + PALETTE[1:])), dotted=savings_years[1:2])
            .properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

# ---------- Net Worth: how are my assets growing? ----------
with net_worth_tab:
    balances = query("""
        select date, account_id, institution || ' · ' || account_name as account, initcap(owner) as owner,
               account_group, is_linked, net_worth_contribution as value, snapshot_date
        from gold.daily_balances
    """)
    balances['date'] = pd.to_datetime(balances['date'])
    # Start once every account linked in the initial setup (first 30 days) has history, so that
    # setup doesn't look like growth. Accounts added later are backfilled (below). Setup is counted
    # from when the daily Plaid sync began, not the oldest balance: two Chase accounts have 2025
    # balances from the CSV backfill, which would otherwise start the chart before most accounts existed.
    first_seen = balances[balances['is_linked']].groupby('account_id')['date'].min()
    start = first_seen[first_seen <= PLAID_SYNC_START + pd.Timedelta(days=30)].max()
    balances = balances[balances['date'] >= start]

    # An account added after the start counts at its first balance on every day before it, as if it
    # had always been there, unchanged, so adding one isn't a jump in net worth or counted as growth.
    # The charts and growth use this history; the Accounts table keeps the real balances
    first = balances.loc[balances.groupby('account_id')['date'].idxmin()].rename(columns={'date': 'first_date'})
    earlier = first.merge(pd.DataFrame({'date': balances['date'].unique()}), how='cross')
    history = pd.concat([balances, earlier[earlier['date'] < earlier['first_date']].drop(columns='first_date')])

    daily = history.groupby('date', as_index=False)['value'].sum()
    latest_date = daily['date'].max()
    month_ago_date = max(latest_date - pd.Timedelta(days=30), start)
    worth_now = daily.loc[daily['date'] == latest_date, 'value'].iloc[0]

    def growth(since):
        then = daily.loc[daily['date'] == since, 'value'].iloc[0]
        change = worth_now - then
        return money(change, sign=True), f'{change / then:+.1%}'

    now_col, month_col, start_col = st.columns(3)
    now_col.metric('Net worth', money(worth_now), border=True, height='stretch')
    month_change, month_pct = growth(month_ago_date)
    month_col.metric('Last 30 days', month_change, delta=month_pct, border=True, height='stretch')
    quarter_change, quarter_pct = growth(max(latest_date - pd.Timedelta(days=90), start))
    start_col.metric('Last 90 days', quarter_change, delta=quarter_pct, border=True, height='stretch')

    # mark accounts added after the start, on the day they were added
    first_day = balances[balances['date'] == balances.groupby('account_id')['date'].transform('min')]
    added = first_day[first_day['date'] > start].groupby('date')['value'].agg(['size', 'sum'])
    added_notes = {d: f'{n} account{"s" if n > 1 else ""} added ({money(v, sign=True)})'
                   for d, n, v in added.itertuples()}

    worth_col, moved_col = st.columns(2)
    with worth_col:
        st.subheader('Net Worth', help='An account added after the start is counted at its first balance on the days '
                     'before it was added, so adding one shows as no change rather than a jump')
        st.altair_chart(
            line_chart(daily.assign(series='Net worth'), 'date', 'value', 'series', '%b %d', {'Net worth': BRAND},
                       zero=False, notes=added_notes).properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

    groups = ['Cash', 'Investments', 'Retirement']

    with moved_col:
        st.subheader('What Moved Net Worth', help='Monthly net worth change. Market: investment gains and losses, not '
                     'counting money you put in. Net savings: everything else, mostly income minus spending.')
        # month-end values; the first month is the partial one the history starts in, so it has no change
        invested = history[history['account_group'].isin(['Investments', 'Retirement'])].groupby('date')['value'].sum()
        month_end = pd.DataFrame({'total': daily.set_index('date')['value'], 'invested': invested})
        month_end = month_end.groupby(month_end.index.to_period('M')).last().diff().dropna()
        deposits = query('select month, deposits from gold.monthly_investment_deposits')
        deposits = deposits.set_index(pd.to_datetime(deposits['month']).dt.to_period('M'))['deposits'].astype(float)
        moved = pd.DataFrame({'month': month_end.index.to_timestamp(), 'total': month_end['total'].values})
        moved['market'] = (month_end['invested'] - deposits.reindex(month_end.index).fillna(0)).values
        moved['saving'] = moved['total'] - moved['market']
        # the month's net change as a label just past the end of its stack: above it when net worth went up,
        # below it when it went down (positive parts stack up from $0, negative parts down)
        moved['top'] = moved[['market', 'saving']].clip(lower=0).sum(axis=1)
        moved['bottom'] = moved[['market', 'saving']].clip(upper=0).sum(axis=1)
        moved['net'] = moved['total'].map(lambda v: money(v, sign=True))
        moved_parts = ['Market', 'Net savings']
        bars = pd.concat([moved.assign(part=p, amount=moved[c]) for p, c in zip(moved_parts, ['market', 'saving'])])
        bars['rank'] = bars['part'].map({p: i for i, p in enumerate(moved_parts)})
        moved_tooltip = [alt.Tooltip('label:N', title='Month')] + [
            alt.Tooltip(f'{field}:Q', title=title, format='$,.0f') for field, title in (
                ('market', 'Market'), ('saving', 'Net savings'), ('total', 'Net worth change'))]
        # dotted line at $0, so gains and losses read at a glance (like the rolling return chart)
        moved_zero = alt.Chart(pd.DataFrame({'amount': [0]})).mark_rule(color=OTHER, strokeDash=[2, 2]).encode(
            y='amount:Q')
        net_labels = alt.Chart(moved).encode(x=month_axis(moved), text='net:N')
        net_up = net_labels.mark_text(dy=-8, fontSize=12, color=OTHER).encode(y='top:Q').transform_filter(
            'datum.total >= 0')
        net_down = net_labels.mark_text(dy=12, fontSize=12, color=OTHER).encode(y='bottom:Q').transform_filter(
            'datum.total < 0')
        st.altair_chart(
            alt.layer(alt.Chart(bars).mark_bar(cornerRadius=3, stroke='white', strokeWidth=2).encode(
                x=month_axis(bars), y=alt.Y('amount:Q', title=None, axis=alt.Axis(format='$,.0f')),
                color=alt.Color('part:N', title=None, sort=moved_parts,
                                scale=alt.Scale(domain=moved_parts, range=PALETTE[:2]),
                                # inside the plot, so the chart is the same height as Net Worth beside it
                                legend=alt.Legend(orient='top-right', direction='horizontal')),
                order=alt.Order('rank:Q'), tooltip=moved_tooltip,
            ), moved_zero, net_up, net_down).properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

    # What made up the change in the tiles' periods: each holding's market gain or loss, then net savings,
    # adding up to the net worth change. Builds on What Moved Net Worth, which splits it the same way by month
    title_col, period_col = st.columns([4, 1.2], vertical_alignment='bottom')
    title_col.subheader('What Made Up the Change', help=(
        "The net worth change in the period, built up from what moved it: each holding's gain or loss from "
        "price moves, largest first, then accounts with no synced holdings, then net savings: everything else, "
        "as in What Moved Net Worth, mostly income minus spending. Green adds to net worth, red takes away."))
    window = period_col.segmented_control('Period', ['30 days', '90 days'], default='30 days',
                                          label_visibility='collapsed', key='made_up_period') or '30 days'
    # the same start as the tiles above, so the total matches theirs
    since = max(latest_date - pd.Timedelta(days=int(window.split()[0])), start)

    # Each account's market part: an investment account's change less the money moved in or out that its
    # brokerage recorded (a flow on day d shows in the next morning's balance). Hand-entered accounts record
    # no flows, so all their change counts as market, as in What Moved Net Worth. Cash and cards have none
    ends = history[history['date'].isin([since, latest_date])]
    by_account = ends.pivot_table(index='account', columns='date', values='value', aggfunc='sum', fill_value=0)
    change = by_account[latest_date] - by_account[since]
    kinds = ends.drop_duplicates('account').set_index('account').reindex(change.index)
    invested = kinds['account_group'].isin(['Investments', 'Retirement'])
    linked = kinds['is_linked'].astype(bool)
    flows = query('select date, account, amount from gold.investment_flows')
    flow_dates = pd.to_datetime(flows['date'])
    flows = flows[(flow_dates >= since) & (flow_dates < latest_date)]
    moved_in = flows.groupby('account')['amount'].sum().reindex(change.index, fill_value=0)
    market = (change - moved_in.where(linked, 0)).where(invested, 0)

    # Was it the market? The synced investment accounts' market part against the S&P 500 over the same days,
    # within 2 points counting as in line with it
    spy = query("select price_date, close from gold.security_prices where ticker = 'SPY'")
    spy = spy.set_index(pd.to_datetime(spy['price_date']))['close']
    spy = spy.reindex(pd.date_range(spy.index.min(), latest_date)).ffill().shift(1)  # the previous close
    synced = invested & linked
    invest_return = market[synced].sum() / by_account.loc[synced, since].sum()
    spy_return = spy.get(latest_date) / spy.get(since) - 1
    if pd.notna(spy_return):
        gap = invest_return - spy_return
        verdict = ('in line with the market, so the market moved, not something specific to what you hold'
                   if abs(gap) <= 0.02 else 'you did better than the market' if gap > 0
                   else 'you did worse than the market; the biggest bars below show where')

        def moved(r):
            return f"{'rose' if r >= 0 else 'fell'} {abs(r):.1%}"

        st.caption(f'From price moves alone, your investments {moved(invest_return)} while the S&P 500 '
                   f'{moved(spy_return)}: {verdict}.')

    # Each holding's part: its shares times its price change, from the last holdings snapshot on or before
    # the start (there's none on days the sync was down)
    held = query("select snapshot_date as date, ticker, account, quantity, price "
                 "from gold.holdings_history where ticker <> 'Cash'")
    held['date'] = pd.to_datetime(held['date'])
    held['holding'] = held['ticker'] + ' · ' + held['account']
    held_since = held.loc[held['date'] <= since, 'date'].max()
    held = market_moves(held[held['date'] >= (held_since if pd.notna(held_since) else since)])
    names = query('select ticker, security_type, security_name from gold.holdings').drop_duplicates('ticker')
    names = names.set_index('ticker')
    by_ticker = held.sort_values('date').groupby('ticker')
    holdings = pd.DataFrame({
        'amount': by_ticker['market'].sum(),
        'price': by_ticker['price'].last() / by_ticker['price'].first() - 1,
        'account': by_ticker['account'].agg(lambda a: ', '.join(sorted(set(a)))),
    }).join(names)
    holdings = holdings.reindex(holdings['amount'].abs().sort_values(ascending=False).index)
    with_holdings = market.index.isin(held['account'])

    # The rows: every holding, accounts without holdings, and the gap between the holdings and their accounts'
    # balances, which add up to the market part; then net savings, adding up to the net worth change. The gap:
    # holdings prices can lag the balance by a day, a start inside a sync outage has no holdings snapshot that
    # day, and reinvested dividends arrive as shares, not gains.
    # A holding reads "(VOO) Vanguard S&P 500 ETF". Names come as "issuer - fund": a fund keeps the fund
    # part, a stock the company ("Visa Inc - Ordinary Shares - Class A" is Visa Inc). A 401K fund's code
    # (VANG.TARG.2060.PLUS) isn't a ticker, so it shows just its name
    def holding_label(ticker, kind, name):
        parts = name.split(' - ')
        short = parts[1] if len(parts) > 1 and kind != 'equity' else parts[0]
        return f'({ticker}) {short}' if len(ticker) <= 5 else short

    steps = [dict(label=holding_label(t, r['security_type'], r['security_name']), amount=r['amount'],
                  name=r['security_name'],
                  account=r['account'], price=r['price']) for t, r in holdings.iterrows()]
    steps += [dict(label='Accounts without holdings', amount=market[~with_holdings].sum(),
                   name='Investment accounts with no synced holdings, like hand-entered ones'),
              dict(label='Timing & dividends', amount=market[with_holdings].sum() - holdings['amount'].sum(),
                   name='Where holdings and account balances disagree: holdings prices a day behind, a start date '
                        'during a sync outage, and reinvested dividends'),
              dict(label='Net savings', amount=change.sum() - market.sum(),
                   name='Everything but the market: mostly income minus spending')]
    steps = pd.DataFrame([s for s in steps if abs(s['amount']) >= 1])
    # gains first, then losses, each keeping the order above: holdings largest first, then the rest
    steps = steps.sort_values('amount', key=lambda a: a < 0, kind='stable')
    # each bar runs from the running total to the running total plus its amount; the total row from $0
    steps['end'] = steps['amount'].cumsum()
    steps['start'] = steps['end'] - steps['amount']
    steps = pd.concat([steps, pd.DataFrame([dict(label='Net worth change', amount=change.sum(), start=0,
                                                 end=change.sum())])], ignore_index=True)
    steps['left'] = steps[['start', 'end']].min(axis=1)
    steps['right'] = steps[['start', 'end']].max(axis=1)
    steps['text'] = steps['amount'].map(lambda v: money(v, sign=True))
    steps['sign'] = steps['amount'].map(lambda v: 'Gain' if v >= 0 else 'Loss')

    # one row per bar, so every label fits, read top to bottom
    y = alt.Y('label:N', sort=list(steps['label']), title=None, axis=alt.Axis(labelLimit=320))
    # room on both sides for the amounts beside the bars at the ends
    low, high = min(steps['left'].min(), 0), max(steps['right'].max(), 0)
    pad = (high - low) * 0.12
    step_bars = alt.Chart(steps).mark_bar(cornerRadius=3).encode(
        y=y, x=alt.X('start:Q', title=None, axis=alt.Axis(format='$,.0f'),
                     scale=alt.Scale(domain=[low - pad, high + pad], nice=False)), x2='end:Q',
        color=alt.Color('sign:N', legend=None, scale=alt.Scale(domain=['Gain', 'Loss'], range=['#30a46c', '#e5484d'])),
        tooltip=[alt.Tooltip('label:N', title=' '), alt.Tooltip('name:N', title='What'),
                 alt.Tooltip('account:N', title='Account'), alt.Tooltip('price:Q', title='Price change', format='+.1%'),
                 alt.Tooltip('amount:Q', title='Change', format='$,.0f')],
    )
    step_zero = alt.Chart(pd.DataFrame({'amount': [0]})).mark_rule(color=OTHER, strokeDash=[2, 2]).encode(x='amount:Q')
    # a line above the total, halfway to the bar before it, running left across the labels too
    step_divider = alt.Chart(steps.tail(1)).mark_rule(color='#d9d9d9', yOffset=-3).encode(
        y=alt.Y('label:N', sort=list(steps['label']), bandPosition=0),
        x=alt.value(-280), x2=alt.value('width'))
    # each amount just past its bar's end: right of a gain, left of a loss
    step_labels = alt.Chart(steps).encode(y=y, text='text:N')
    step_up = step_labels.mark_text(align='left', dx=4, fontSize=12, color=OTHER).encode(x='right:Q').transform_filter(
        'datum.amount >= 0')
    step_down = step_labels.mark_text(align='right', dx=-4, fontSize=12, color=OTHER).encode(x='left:Q').transform_filter(
        'datum.amount < 0')
    fresh(st, 'made_up', (window, float(change.sum()))).altair_chart(
        alt.layer(step_bars, step_divider, step_zero, step_up, step_down).properties(height=alt.Step(24)),
        use_container_width=True)

    by_group = history[history['account_group'].isin(groups)].groupby(['date', 'account_group'], as_index=False)['value'].sum()
    by_group['rank'] = by_group['account_group'].map({g: i for i, g in enumerate(groups)})
    by_group['share'] = by_group['value'] / by_group.groupby('date')['value'].transform('sum')
    group_scale = alt.Scale(domain=groups, range=PALETTE[:len(groups)])
    left, right = st.columns(2)

    with left:
        st.subheader('Assets by Type', help='Credit card balances are subtracted from net worth but not shown here')
        st.altair_chart(
            line_chart(by_group, 'date', 'value', 'account_group', '%b %d', dict(zip(groups, PALETTE)))
            .properties(height=CHART_HEIGHT),
            use_container_width=True,
        )

    with right:
        st.subheader('Asset Mix', help='Share of total assets by type')
        mix = alt.Chart(by_group).mark_area(stroke='white', strokeWidth=1).encode(
            x=alt.X('date:T', title=None, axis=alt.Axis(format='%b %d')),
            y=alt.Y('value:Q', title=None, stack='normalize', axis=alt.Axis(format='.0%')),
            color=alt.Color('account_group:N', title=None, sort=groups, scale=group_scale, legend=None),
            order=alt.Order('rank:Q'),
        )
        _, mix_rule = crosshair(by_group, 'date', 'account_group', 'share', '.0%', groups)
        mix_ends = stack_midpoints(by_group[by_group['date'] == latest_date], 'account_group', 'share', 'rank')
        mix_labels = end_labels(mix_ends, mix.encoding.x, 'mid', 'account_group', group_scale, '.0%', gap=0.05, top=1, floor=0,
                                  show_value=True, value_text=lambda v: f'{v:.0%}', value='share')
        st.altair_chart(alt.layer(mix, mix_rule, *mix_labels).properties(height=CHART_HEIGHT), use_container_width=True)

    st.subheader('Accounts')
    accounts = balances[balances['date'] == latest_date].merge(
        balances.loc[balances['date'] == month_ago_date, ['account_id', 'value']].rename(columns={'value': 'value_month_ago'}),
        on='account_id', how='left',
    )
    accounts['change'] = accounts['value'] - accounts['value_month_ago']
    accounts['group_rank'] = accounts['account_group'].map({g: i for i, g in enumerate(groups + ['Credit Cards'])})
    accounts['size'] = accounts['value'].abs()
    accounts = accounts.sort_values(['group_rank', 'size'], ascending=[True, False])
    updated = pd.to_datetime(accounts['snapshot_date'])
    accounts['stale'] = updated < latest_date - pd.Timedelta(days=30)
    accounts['last_updated'] = updated.dt.strftime('%b %d, %Y') + accounts['stale'].map({True: ' (STALE)', False: ''})

    def cents(x):
        return f"{'-' if x < 0 else ''}${abs(x):,.2f}"

    def signed_cents(x):
        # text, so a new account shows blank rather than "None"
        return '' if pd.isna(x) else f"{'+' if x > 0 else ''}{cents(x)}"

    def change_color(v):
        color = '#30a46c' if v.startswith('+') else '#e5484d' if v.startswith('-') else None
        return f'color: {color}; text-align: right' if color else 'text-align: right'

    table = accounts[['account', 'owner', 'account_group', 'value', 'change', 'last_updated']].assign(
        change=accounts['change'].map(signed_cents), owner=accounts['owner'].fillna(''))
    st.dataframe(
        table.style
        .format({'value': cents})
        .map(change_color, subset=['change'])
        .map(lambda v: 'color: #e5484d' if v.endswith('(STALE)') else '', subset=['last_updated']),
        hide_index=True,
        height=table_height(table),
        column_config={
            'account': 'Account',
            'owner': 'Owner',
            'account_group': 'Type',
            'value': 'Value',
            'change': '30-day Change',
            'last_updated': 'Last Updated',
        },
    )
    stale = accounts[accounts['stale']]
    if len(stale):
        st.caption(escape_dollars(
            f'{len(stale)} accounts have no balance in over 30 days and are carried forward at their last value: '
            f'{money(stale["value"].sum())} in total. Update them with scripts/update_balance.py.'))

# ---------- Holdings: what's in my investment accounts? ----------
with holdings_tab:
    holdings = query('select * from gold.holdings where snapshot_date = (select max(snapshot_date) from gold.holdings)')
    history = query('select snapshot_date as date, source, ticker, account, security_type, quantity, price, '
                    'value, cost_basis from gold.holdings_history')
    history['date'] = pd.to_datetime(history['date'])
    history['holding'] = history['ticker'] + ' · ' + history['account']
    history['security_type'] = history['security_type'].str.title().replace({'Etf': 'ETF'})
    latest = history[history['date'] == history['date'].max()]
    end_date = history['date'].max()
    first_snapshot = history.loc[history['source'] == 'snapshot', 'date'].min()
    all_rows, _ = select_holdings(history, latest, ([], [], []))
    # read from the database so account names stay out of the code
    unlinked = query("""
        select distinct institution || ' · ' || account_name as account
        from gold.daily_balances
        where owner = 'wife' and account_group in ('Investments', 'Retirement')
          and account_id not in (select account_id from gold.holdings)
        order by 1
    """)['account']
    if len(unlinked):
        st.caption(f"Not included yet: {', '.join(unlinked)}.")
    with_basis = holdings[holdings['cost_basis'].notna()]
    gain = with_basis['gain'].sum()

    value_col, gain_col, unknown_col = st.columns(3)
    value_col.metric('Holdings value', money(holdings['value'].sum()), border=True, height='stretch',
                     help='What all the investments are worth today, including cash and 401K funds.')
    gain_col.metric('Unrealized gain', money(gain, sign=True), delta=f'{gain / with_basis["cost_basis"].sum():+.1%}',
                    border=True, height='stretch',
                    help="What you'd make selling everything today, before taxes: what it's worth minus what was "
                         "paid. Only counts investments with a cost basis.")
    unknown_col.metric('No cost basis', money(holdings['value'].sum() - with_basis['value'].sum()), border=True,
                       height='stretch', help="What cash and 401K funds are worth. The bank or brokerage doesn't "
                                              "report what was paid for them, so they have no gain to show.")
    st.caption(
        "Gains and charts cover only holdings with a cost basis, so they exclude cash and 401K.  \n"
        f"Before {first_snapshot:%b %d, %Y}, history is rebuilt from the purchase dates of the shares held then and "
        "Yahoo Finance closing prices. Shares sold earlier aren't counted, so performance there is approximate.")


    # Each section: its own filters and period; all holdings on the left, the filtered ones on the right
    tip_heading(st, [('Performance: Value', VALUE_HELP), ('vs Cost Basis', COST_BASIS_HELP)])
    filters, period = holding_filters(history, latest, 'performance')
    selected, _ = select_holdings(history, latest, filters)
    all_col, selected_col = st.columns(2)
    all_col.markdown('#### All Holdings')
    performance_panel(all_col, all_rows, period, end_date, 'performance_all', help=(
        "Put in: for ALL, the money invested (the cost basis). For a shorter period, what the holdings were "
        "already worth at its start plus anything added since, so earlier growth isn't counted again and the "
        "gain is only what was earned in the period.\n\n"
        "Gain: what they're worth now minus what was put in.\n\n"
        "The %: how the investments themselves did, the way a fund reports its return, so depositing money doesn't "
        "change it. Reinvested dividends aren't counted as gains, so it's a little under the full return."))
    selected_col.markdown('#### Selected Holdings')
    performance_panel(selected_col, selected, period, end_date, 'performance_selected')

    # Trailing 1-year price returns as of each day (see rolling_year), against the S&P 500 (SPY) at the
    # previous close, like the morning snapshots
    st.subheader('Performance: Rolling 1-Year Return vs S&P 500', help=(
        "For each day, how much the investments grew over the year before it, against the S&P 500 (SPY). "
        "It only counts market moves, so depositing money doesn't raise it. Dividends aren't "
        "counted for either."))
    rolling_filters, rolling_period = holding_filters(history, latest, 'rolling')
    spy = query("select price_date, close from gold.security_prices where ticker = 'SPY'")
    spy = spy.set_index(pd.to_datetime(spy['price_date']))['close']
    spy = spy.reindex(pd.date_range(spy.index.min(), end_date)).ffill().shift(1)
    spy_rolling = spy / spy.shift(365) - 1
    rolling_selected, _ = select_holdings(history, latest, rolling_filters)
    all_col, selected_col = st.columns(2)
    all_col.markdown('#### All Holdings')
    rolling_panel(all_col, all_rows, rolling_period, end_date, spy_rolling, 'rolling_all')
    selected_col.markdown('#### Selected Holdings')
    rolling_panel(selected_col, rolling_selected, rolling_period, end_date, spy_rolling, 'rolling_selected')

    st.subheader('Holdings')
    holdings['security_type'] = holdings['security_type'].str.title().replace({'Etf': 'ETF'})
    # by type (alphabetical, cash last), then largest first
    holdings = holdings.sort_values(['security_type', 'value'], ascending=[True, False],
                                    key=lambda c: c.replace('Cash', '~') if c.name == 'security_type' else c)
    table = holdings[['ticker', 'security_name', 'account', 'security_type', 'value', 'cost_basis', 'gain', 'gain_pct']].rename(columns={'ticker': 'Ticker', 'security_name': 'Name', 'account': 'Account', 'security_type': 'Type',
                      'value': 'Value', 'cost_basis': 'Cost Basis', 'gain': 'Gain', 'gain_pct': 'Gain %'})
    html_table(
        table,
        {'Value': cents, 'Cost Basis': cents, 'Gain': signed_cents, 'Gain %': '{:+.1%}'},
        help={
            'Type': "ETF: exchange-traded fund. Equity: a single company's stock. Mutual Fund: a pooled fund "
                    "priced once a day; every 401K holding is shown as one. Cash: uninvested cash.",
            'Gain': "Value minus cost basis: what you'd make if you sold today, before taxes.",
        },
        colored=('Gain', 'Gain %'),
    )

# ---------- Ask: questions about the numbers, answered by the local model ----------
if ask_tab:
    with ask_tab[0]:
        st.subheader('Ask about your finances', help='Answered by Gemma 4 running on this Mac, so nothing leaves '
                     'it. It looks things up with read-only SQL on the gold tables and does its math with a '
                     'calculator; open "Show work" under an answer to see each step. It can still get things '
                     'wrong: check the queries, or the numbers in the other tabs.')
        if 'chat' not in st.session_state:
            st.session_state.chat = []

        def show_step(tool, tool_input, output):
            st.code(tool_input, language='sql' if tool == 'run_sql' else None)
            st.code(output, language=None)

        chat = st.container(height=500)
        for message in st.session_state.chat:
            with chat.chat_message(message['role']):
                if message.get('steps'):
                    with st.status(f'Show work ({len(message["steps"])} steps)', state='complete'):
                        for step in message['steps']:
                            show_step(*step)
                st.markdown(escape_dollars(message['content']))
        if question := st.chat_input('e.g. How much did we spend at restaurants on weekends this year?'):
            st.session_state.chat.append({'role': 'user', 'content': question})
            chat.chat_message('user').markdown(escape_dollars(question))
            steps = []
            with chat.chat_message('assistant'):
                # median of the last 20 answers; how long this one takes depends on how many queries it runs
                usual = query('select percentile_cont(0.5) within group (order by seconds) as median from '
                              '(select seconds from ops.ask_runs where success order by asked_at desc limit 20) r'
                              )['median'].iloc[0]
                # the dancing toast and a ticking timer while the model works, cleared once it answers or fails
                thinking = st.empty()
                with thinking.container(horizontal=True, vertical_alignment='center'):
                    st.markdown(SMALL_DANCING_ICON, unsafe_allow_html=True, width='content')
                    timer = st.empty()
                messages = [{'role': 'system', 'content': ask_system_prompt()}] + [
                    {'role': m['role'], 'content': m['content']} for m in st.session_state.chat]
                start = time.monotonic()
                try:
                    with st.status('Show work', state='running') as status:
                        # the model runs in a worker thread so this loop can tick the timer; the thread only
                        # appends to steps, and this loop draws them (Streamlit calls must stay on this thread)
                        with ThreadPoolExecutor(max_workers=1) as pool:
                            future = pool.submit(ask_llm, messages, lambda *step: steps.append(step))
                            shown = 0
                            while True:
                                for step in steps[shown:len(steps)]:
                                    show_step(*step)
                                    shown += 1
                                status.update(label=f'Show work ({shown} steps)')
                                timer.caption(f'Thinking… {time.monotonic() - start:.0f}s'
                                              + (f' (usually ~{usual:.0f}s)' if pd.notna(usual) else ''))
                                if future.done():
                                    break
                                time.sleep(1)
                            answer = future.result()
                        status.update(label=f'Show work ({len(steps)} steps)', state='complete', expanded=False)
                except requests.RequestException as e:
                    thinking.empty()
                    log_ask_run(time.monotonic() - start, len(steps), False)
                    st.session_state.chat.pop()
                    st.error(f'The local model failed ({LLM_URL}): {e}')
                else:
                    thinking.empty()
                    log_ask_run(time.monotonic() - start, len(steps), True)
                    st.markdown(escape_dollars(answer))
                    st.session_state.chat.append({'role': 'assistant', 'content': answer, 'steps': steps})

# ---------- FIRE (work in progress): what do my assets earn me each month? ----------
with fire_tab:
    st.subheader('Passive Income', help=(
        'A rough estimate from simple assumptions, not from the actual holdings: what the money invested and '
        'in the high-yield savings account earns. Other cash earns nothing.'))
    fire_balances = query("""
        select account_id, institution || ' · ' || account_name as account, account_group, balance
        from gold.daily_balances
        where date = (select max(date) from gold.daily_balances)
    """)
    # A high-yield savings account: a cash account whose latest interest payment (in the last 45 days) works out
    # to 1% a year or more, found from the data so no account name is in the code
    last_interest = query("""
        select distinct on (account_id) account_id, amount as last_interest
        from gold.transactions
        where description ~* 'interest' and amount > 0 and transaction_date >= current_date - 45
        order by account_id, transaction_date desc
    """)
    cash = fire_balances[fire_balances['account_group'] == 'Cash'].merge(last_interest, on='account_id', how='left')
    cash['paid_rate'] = cash['last_interest'].fillna(0) * 12 / cash['balance']
    hysa = cash[cash['paid_rate'] >= 0.01]
    hysa_balance = hysa['balance'].sum()
    paid_rate = hysa['last_interest'].sum() * 12 / hysa_balance if hysa_balance else 0.0
    invested = fire_balances.loc[fire_balances['account_group'].isin(['Investments', 'Retirement']), 'balance'].sum()

    market_col, hysa_col, _ = st.columns(3)
    market_rate = market_col.number_input('Market return (% a year)', 0.0, 15.0, 4.0, 0.5, key='fire_market_rate',
                                          help='Gains, realized or not, plus dividends') / 100
    hysa_rate = hysa_col.number_input('HYSA rate (% a year)', 0.0, 10.0, round(paid_rate * 100, 1), 0.1,
                                      key='fire_hysa_rate', help="Starts at what it paid last month") / 100
    market_month = invested * market_rate / 12
    hysa_month = hysa_balance * hysa_rate / 12

    # average spend over the last 12 full months, as the This Month tab's typical month uses
    avg_spend = query('select avg_monthly_spend from gold.mtd_avg_reference limit 1')['avg_monthly_spend'].iloc[0]

    total_col, market_col, hysa_col, spend_col = st.columns(4)
    total_col.metric('Passive income', f'{money(market_month + hysa_month)}/mo', border=True, height='stretch',
                     help=f'{money((market_month + hysa_month) * 12)} a year')
    market_col.metric('Market', f'{money(market_month)}/mo', border=True, height='stretch',
                      help=f'{money(invested)} in investment and retirement accounts × {market_rate:.1%} a year')
    hysa_col.metric('HYSA interest', f'{money(hysa_month)}/mo', border=True, height='stretch',
                    help=f"{money(hysa_balance)} in {', '.join(hysa['account']) or 'no high-yield account'} "
                         f'× {hysa_rate:.1%} a year')
    spend_col.metric('Monthly spend', f'{money(avg_spend)}/mo', border=True, height='stretch',
                     help='Average of the last 12 full months of spending')

    # the formulas with today's numbers, so the estimate can be checked by hand
    st.markdown('#### How it\'s calculated')
    st.markdown(escape_dollars(
        f'- **Market** = invested × market return ÷ 12 = {money(invested)} × {market_rate:.1%} ÷ 12 = '
        f'**{money(market_month)}/mo**. Invested is every investment and retirement account, including '
        'hand-entered ones. The return is an assumption, not what the holdings actually did: it stands for '
        'gains, realized or not, plus dividends.\n'
        f'- **HYSA interest** = HYSA balance × HYSA rate ÷ 12 = {money(hysa_balance)} × {hysa_rate:.1%} ÷ 12 = '
        f'**{money(hysa_month)}/mo**. A cash account counts as a HYSA when its latest interest payment (in the last '
        '45 days) works out to 1% a year or more; the rate starts at that payment × 12 ÷ the balance. Other cash '
        'earns nothing.\n'
        f'- **Passive income** = Market + HYSA interest = {money(market_month)} + {money(hysa_month)} = '
        f'**{money(market_month + hysa_month)}/mo**, or {money((market_month + hysa_month) * 12)} a year.\n'
        f'- **Monthly spend** = last 12 full months of spending ÷ 12 = {money(avg_spend * 12)} ÷ 12 = '
        f'**{money(avg_spend)}/mo**. Spending is the same as on the This Month and This Year tabs: '
        'every expense except transfers (card payments are transfers, so purchases count once), less refunds.'))

# ---------- Appendix: how to use the dashboard, and is the data still coming in? ----------
with appendix_tab:
    st.subheader("What's in each tab")
    st.markdown(
        '- **Net Worth**: total net worth over time, assets by type and mix, and every account\'s latest balance.\n'
        '- **Investments**: holdings in your investment accounts, with gains and rolling 1-year return vs the S&P 500.\n'
        '- **This Month**: discretionary and total spending so far vs your typical month pace, by category, and top merchants.\n'
        '- **This Year**: year-to-date spend and savings, monthly Housing & Bills and discretionary spend (filterable by category) vs last year, and net cash flow.\n'
        '- **Transactions**: every transaction, searchable and filterable by date, category and account, and your active subscriptions.\n'
        '- **FIRE (WIP)**: a rough monthly passive income estimate from your invested balance and high-yield savings, '
        'with the return and interest rate as editable assumptions.')

    st.subheader('How to use the line charts')
    st.markdown(
        '- Click a line or its label to show only that line.\n'
        '- Option-click to hide a line (you can hide several).\n'
        '- Double-click to bring them all back.')

    st.subheader('Bank link health', help=(
        'Whether each bank login still works, checked by the daily sync. Needs sign-in: the bank wants you to log '
        'in again through the Plaid link page. Expiring soon: access ends within 30 days. Out of date: '
        'Plaid had gotten nothing new from the bank for 3 days when checked.'))
    links = query('select * from gold.bank_links order by enrollment').merge(
        syncs[['enrollment', 'success']], on='enrollment', how='left')

    def link_status(link):
        if link.error_code == 'ITEM_LOGIN_REQUIRED':
            return '🔴 Needs sign-in'
        if pd.notna(link.error_code):
            return f'🔴 {link.error_code}'
        if link.success is False:
            return '🔴 Last sync failed'
        if pd.notna(link.access_expires) and link.access_expires < pd.Timestamp.now(tz='UTC') + pd.Timedelta(days=30):
            return '🟡 Expiring soon'
        if pd.isna(link.last_bank_update) or link.checked_at - link.last_bank_update > pd.Timedelta(days=3):
            return '🟡 Out of date'
        return '🟢 Healthy'

    def pacific(column, date_format):
        return ['' if pd.isna(t) else f'{t.tz_convert("America/Los_Angeles"):{date_format}}' for t in column]

    html_table(pd.DataFrame({
        'Login': links['enrollment'].str.replace('_', ' ').str.title(),
        'Bank': links['institution'],
        'Status': [link_status(link) for link in links.itertuples()],
        'Last Bank Update': pacific(links['last_bank_update'], '%b %-d, %-I:%M %p'),
        'Access Expires': [t or 'No end date' for t in pacific(links['access_expires'], '%b %-d, %Y')],
        'Checked': pacific(links['checked_at'], '%b %-d, %-I:%M %p'),
    }), help={'Last Bank Update': 'When Plaid last got data from the bank',
              'Access Expires': 'When the bank will ask you to sign in again'})

    # keep last: the GIF always sits at the bottom of the tab, centered, with the last sync in the
    # bottom right corner (equal side columns keep the GIF centered)
    _, gif_col, sync_col = st.columns(3, vertical_alignment='bottom')
    with gif_col.container(horizontal_alignment='center'):
        st.image(DANCING_ICON)
    with sync_col.container(horizontal_alignment='right'):
        # syncs comes from the This Month tab, which also warns about failed syncs
        last_sync = pd.Timestamp(syncs['started_at'].max()).tz_convert('America/Los_Angeles')
        st.metric('Last bank sync', f'{last_sync:%b %d, %-I:%M %p}', width='content')
