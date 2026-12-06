# app.py
import json
import math
import os
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template_string,
    send_from_directory,
    url_for,
)
from flask_login import LoginManager, current_user, login_required, login_user, logout_user

from analysis.pipeline import (
    PROJECT_TITLE,
    TOPIC_ID,
    PipelineError,
    run_full_pipeline,
)
from forms import LoginForm, LogoutForm, RegisterForm, RunAnalysisForm
from models import User, db


def build_spider_web_emblem(size: int = 44) -> str:
    """Original Spider-Man-inspired radial web emblem drawn as inline SVG."""
    cx = cy = 50
    spokes = 10
    parts = []
    for i in range(spokes):
        angle = 2 * math.pi * i / spokes - math.pi / 2
        x2 = cx + 46 * math.cos(angle)
        y2 = cy + 46 * math.sin(angle)
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{x2:.1f}" y2="{y2:.1f}"/>')
    for radius in (13, 25, 37):
        pts = " ".join(
            f"{cx + radius * math.cos(2 * math.pi * i / spokes - math.pi / 2):.1f},"
            f"{cy + radius * math.sin(2 * math.pi * i / spokes - math.pi / 2):.1f}"
            for i in range(spokes)
        )
        parts.append(f'<polygon points="{pts}"/>')
    parts.append(f'<circle cx="{cx}" cy="{cy}" r="5" fill="currentColor" stroke="none"/>')
    return (
        f'<svg class="web-emblem" width="{size}" height="{size}" viewBox="0 0 100 100" '
        f'fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round" '
        f'stroke-linecap="round" aria-hidden="true">{"".join(parts)}</svg>'
    )


BASE_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }} | {{ project_title }}</title>
  <style>
    :root {
      --spidey-red: #D90429;
      --spidey-crimson: #8D0A1F;
      --spidey-dark: #3B030D;
      --spidey-blue: #1D3A8A;
      --ink: #14141F;
      --ink-soft: #555568;
      --bg: #F6F3F4;
      --card: #FFFFFF;
      --line: #E6E0E3;
      --ok: #157347;
      --radius: 14px;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: 'Segoe UI', system-ui, -apple-system, Roboto, Arial, sans-serif;
      line-height: 1.5;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }
    a { color: var(--spidey-red); text-decoration: none; }
    a:hover { text-decoration: underline; }

    @keyframes webPulse {
      0%, 100% { transform: scale(1) rotate(0deg); }
      50% { transform: scale(1.06) rotate(4deg); }
    }
    @keyframes slideUpFade {
      from { opacity: 0; transform: translateY(16px); }
      to { opacity: 1; transform: translateY(0); }
    }
    @keyframes swingBadge {
      0%, 100% { transform: rotate(-2deg); }
      50% { transform: rotate(2deg); }
    }

    .topbar {
      background: linear-gradient(90deg, var(--spidey-dark), var(--spidey-crimson) 52%, var(--spidey-red));
      color: #fff;
      position: sticky;
      top: 0;
      z-index: 20;
      box-shadow: 0 4px 18px rgba(59, 3, 13, .35);
    }
    .topbar-inner {
      max-width: 1180px;
      margin: 0 auto;
      padding: 10px 20px;
      display: flex;
      align-items: center;
      gap: 20px;
      flex-wrap: wrap;
    }
    .brand { display: flex; align-items: center; gap: 12px; color: #fff; }
    .brand:hover { text-decoration: none; }
    .brand .web-emblem { animation: webPulse 6s ease-in-out infinite; flex-shrink: 0; }
    .brand-text { display: flex; flex-direction: column; line-height: 1.1; }
    .brand-text small { font-size: 11px; letter-spacing: 2px; opacity: .85; }
    .brand-text strong { font-size: 15px; letter-spacing: .6px; }
    .nav { display: flex; align-items: center; gap: 6px; margin-left: auto; flex-wrap: wrap; }
    .nav a, .nav button.nav-btn {
      color: #fff;
      background: transparent;
      border: none;
      cursor: pointer;
      font: inherit;
      padding: 8px 13px;
      border-radius: 999px;
      font-weight: 600;
      font-size: 14px;
    }
    .nav a:hover, .nav button.nav-btn:hover { background: rgba(255,255,255,.16); text-decoration: none; }
    .nav a.cta { background: #fff; color: var(--spidey-red); }
    .nav a.cta:hover { background: #ffe3e8; }

    main { flex: 1; width: 100%; max-width: 1180px; margin: 0 auto; padding: 26px 20px 44px; }
    .flash-wrap { margin-bottom: 18px; }
    .flash {
      padding: 12px 16px;
      margin-bottom: 10px;
      border-radius: 10px;
      font-weight: 500;
      border-left: 5px solid;
      background: #fff;
      box-shadow: 0 2px 10px rgba(0,0,0,.06);
    }
    .flash.success { border-color: var(--ok); color: #0f5132; background: #e9f7ef; }
    .flash.error, .flash.danger { border-color: var(--spidey-red); color: #7a0a1c; background: #fdecee; }
    .flash.warning, .flash.info { border-color: var(--spidey-blue); color: #1b2f6b; background: #eaeefb; }

    .card {
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      padding: 22px;
      box-shadow: 0 6px 24px rgba(20, 20, 31, .06);
      animation: slideUpFade .45s ease both;
    }
    .hero {
      position: relative;
      overflow: hidden;
      border-radius: 20px;
      color: #fff;
      padding: 48px 36px;
      background:
        radial-gradient(circle at 88% 18%, rgba(255,255,255,.15), transparent 45%),
        linear-gradient(135deg, var(--spidey-dark), var(--spidey-crimson) 55%, var(--spidey-red));
      animation: slideUpFade .45s ease both;
    }
    .hero .bg-web { position: absolute; right: -55px; top: -55px; color: rgba(255,255,255,.13); }
    .topic-pill {
      display: inline-block;
      background: rgba(255,255,255,.18);
      border: 1px solid rgba(255,255,255,.35);
      padding: 4px 12px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 1px;
      margin-bottom: 12px;
      animation: swingBadge 4s ease-in-out infinite;
    }
    .btn {
      display: inline-block;
      border: none;
      cursor: pointer;
      font: inherit;
      font-weight: 700;
      padding: 10px 20px;
      border-radius: 10px;
      background: var(--spidey-red);
      color: #fff;
      transition: transform .12s ease, background .12s ease;
    }
    .btn:hover { background: var(--spidey-crimson); transform: translateY(-1px); text-decoration: none; }
    .btn.light { background: #fff; color: var(--spidey-red); }
    .btn.ghost { background: transparent; color: #fff; border: 2px solid rgba(255,255,255,.7); }
    .btn.block { width: 100%; }

    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 18px; margin-top: 18px; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 16px; margin-top: 18px; }
    .stat-box {
      background: #fff;
      border: 1px solid var(--line);
      border-top: 4px solid var(--spidey-red);
      border-radius: var(--radius);
      padding: 16px 18px;
    }
    .stat-val { font-size: 26px; font-weight: 800; color: var(--spidey-crimson); }
    .stat-lbl { color: var(--ink-soft); font-size: 13px; }

    .auth-shell {
      max-width: 880px;
      margin: 12px auto;
      display: grid;
      grid-template-columns: 1fr 1fr;
      border-radius: 20px;
      overflow: hidden;
      background: #fff;
      border: 1px solid var(--line);
      box-shadow: 0 16px 40px rgba(59, 3, 13, .22);
      animation: slideUpFade .45s ease both;
    }
    .auth-banner {
      position: relative;
      color: #fff;
      padding: 36px 28px;
      background: linear-gradient(160deg, var(--spidey-dark), var(--spidey-crimson) 55%, var(--spidey-red));
      overflow: hidden;
    }
    .auth-banner .bg-web { position: absolute; right: -45px; bottom: -45px; color: rgba(255,255,255,.14); }
    .auth-panel { padding: 34px 30px; }
    .field { margin-bottom: 14px; }
    .field label { display: block; font-weight: 600; font-size: 14px; margin-bottom: 5px; }
    .field input {
      width: 100%;
      padding: 10px 13px;
      border: 1.5px solid var(--line);
      border-radius: 10px;
      font: inherit;
    }
    .field input:focus { outline: none; border-color: var(--spidey-red); box-shadow: 0 0 0 3px rgba(217,4,41,.14); }
    .err-text { color: var(--spidey-red); font-size: 12.5px; margin-top: 4px; display: block; }

    table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
    th, td { border-bottom: 1px solid var(--line); padding: 8px 10px; text-align: left; }
    th { background: #fdf4f6; color: var(--spidey-crimson); font-weight: 700; }
    .table-wrap { overflow-x: auto; max-height: 360px; overflow-y: auto; border: 1px solid var(--line); border-radius: 10px; }
    img.chart-img { width: 100%; height: auto; border-radius: 10px; border: 1px solid var(--line); display: block; }
    iframe.anim-frame { width: 100%; height: 420px; border: 1px solid var(--line); border-radius: 10px; background: #fff; }
    .note-box { background: #fdf4f6; border-left: 4px solid var(--spidey-red); padding: 10px 14px; border-radius: 8px; margin-top: 10px; font-size: 14px; }
    .muted { color: var(--ink-soft); }

    footer {
      background: var(--spidey-dark);
      color: rgba(255,255,255,.82);
      text-align: center;
      padding: 16px;
      font-size: 13.5px;
    }
    @media (max-width: 760px) {
      .auth-shell { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <a class="brand" href="{{ url_for('home') }}">
        {{ logo_sm|safe }}
        <span class="brand-text">
          <small>{{ topic_id }} &middot; SPIDER-WEB ANALYTICS</small>
          <strong>{{ project_title }}</strong>
        </span>
      </a>
      <nav class="nav">
        <a href="{{ url_for('home') }}">Home</a>
        <a href="{{ url_for('methodology') }}">Methodology</a>
        {% if current_user.is_authenticated %}
          <a href="{{ url_for('dashboard') }}">Dashboard</a>
          <a href="{{ url_for('analysis_view') }}">Dataset &amp; Analysis</a>
          <form method="POST" action="{{ url_for('logout') }}" style="display:inline;">
            {{ logout_form.hidden_tag() }}
            <button type="submit" class="nav-btn">Sign Out</button>
          </form>
        {% else %}
          <a href="{{ url_for('login') }}">Sign In</a>
          <a class="cta" href="{{ url_for('register') }}">Sign Up</a>
        {% endif %}
      </nav>
    </div>
  </header>

  <main>
    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}
        <div class="flash-wrap">
          {% for category, message in messages %}
            <div class="flash {{ category }}">{{ message }}</div>
          {% endfor %}
        </div>
      {% endif %}
    {% endwith %}
    {{ body|safe }}
  </main>

  <footer>
    {{ topic_id }} &mdash; {{ project_title }} | Flask + Flask-WTF + Flask-SQLAlchemy + Flask-Login
  </footer>
</body>
</html>
"""

HOME_TEMPLATE = """
<section class="hero">
  <span class="bg-web">{{ logo_lg|safe }}</span>
  <span class="topic-pill">ASSIGNED TOPIC ID: {{ topic_id }}</span>
  <h1>{{ project_title }}</h1>
  <p>
    <strong>Engineering Problem:</strong> Quantifying effluent temperature changes and cooling rates over documented
    intervals across matched process streams while separating thermal cooling from reheating or sampling variation.
  </p>
  <p>
    <strong>Application Purpose:</strong> A protected Flask analytics portal with a reproducible Python pipeline
    for loading, standardizing, filtering, cleaning, statistical analysis, static visualization, and playable animations.
  </p>
  <div style="margin-top:20px; display:flex; gap:12px; flex-wrap:wrap;">
    {% if current_user.is_authenticated %}
      <a class="btn light" href="{{ url_for('dashboard') }}">Open Research Dashboard</a>
      <a class="btn ghost" href="{{ url_for('analysis_view') }}">Inspect Cleaned Data</a>
    {% else %}
      <a class="btn light" href="{{ url_for('login') }}">Sign In</a>
      <a class="btn ghost" href="{{ url_for('register') }}">Create Account</a>
    {% endif %}
  </div>
</section>

<div class="grid-3">
  <div class="card">
    <h3>Topic &amp; Stream Scope</h3>
    <p class="muted"><strong>{{ topic_id }}</strong> evaluates effluent temperature (deg C), elapsed time (hr), and cooling rate (deg C/hr) within matched process streams.</p>
  </div>
  <div class="card">
    <h3>8-Stage Pipeline</h3>
    <p class="muted">Automated Load, Standardize, Filter, Clean, Analyze, Visualize, Present, and Export using NumPy and Pandas.</p>
  </div>
  <div class="card">
    <h3>Protected Visuals</h3>
    <p class="muted">Includes 3 static graphs and 2 playable data animations served behind authenticated Flask routes.</p>
  </div>
</div>
"""

AUTH_TEMPLATE = """
<div class="auth-shell">
  <div class="auth-banner">
    <span class="bg-web">{{ logo_lg|safe }}</span>
    <span class="topic-pill">{{ topic_id }}</span>
    <h2>{{ banner_title }}</h2>
    <p>{{ banner_desc }}</p>
  </div>
  <div class="auth-panel">
    <h2>{{ form_title }}</h2>
    <form method="POST" novalidate>
      {{ form.hidden_tag() }}
      <div class="field">
        {{ form.email.label }}
        {{ form.email(placeholder="researcher@example.com") }}
        {% for err in form.email.errors %}<span class="err-text">{{ err }}</span>{% endfor %}
      </div>
      <div class="field">
        {{ form.password.label }}
        {{ form.password(placeholder="Enter password") }}
        {% for err in form.password.errors %}<span class="err-text">{{ err }}</span>{% endfor %}
      </div>
      {% if form.confirm_password is defined %}
      <div class="field">
        {{ form.confirm_password.label }}
        {{ form.confirm_password(placeholder="Repeat password") }}
        {% for err in form.confirm_password.errors %}<span class="err-text">{{ err }}</span>{% endfor %}
      </div>
      {% endif %}
      {{ form.submit(class_="btn block") }}
    </form>
    <p class="muted" style="margin-top:14px; font-size:13.5px;">
      {% if is_register %}
        Already have an account? <a href="{{ url_for('login') }}">Sign In</a>
      {% else %}
        Need an account? <a href="{{ url_for('register') }}">Sign Up</a>
      {% endif %}
    </p>
  </div>
</div>
"""

LOGOUT_TEMPLATE = """
<div class="card" style="max-width:620px; margin:24px auto; text-align:center;">
  <div style="color:var(--spidey-red); margin-bottom:10px;">{{ logo_md|safe }}</div>
  <h2>Session Ended ({{ topic_id }})</h2>
  <p class="muted">You have been securely signed out. Protected research routes now require authentication again.</p>
  <a class="btn" href="{{ url_for('login') }}">Return to Sign In</a>
</div>
"""

DASHBOARD_TEMPLATE = """
<div style="display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:12px; margin-bottom:14px;">
  <div>
    <span class="topic-pill" style="color:var(--spidey-crimson); border-color:var(--spidey-red); background:#fdecee;">{{ results.topic_id }}</span>
    <h1 style="margin:0;">{{ results.project_title }}</h1>
    <p class="muted" style="margin:4px 0 0;">
      Filter: <code>{{ results.filter_expression }}</code> &bull;
      Window: {{ results.stats.time_range.start }} to {{ results.stats.time_range.end }} &bull;
      Updated: {{ results.generated_at_utc }}
    </p>
  </div>
  <form method="POST" action="{{ url_for('run_analysis_route') }}">
    {{ run_form.hidden_tag() }}
    {{ run_form.submit(class_="btn") }}
  </form>
</div>

<div class="grid-3">
  <div class="stat-box">
    <div class="stat-val">{{ results.cleaning_summary.final_row_count }}</div>
    <div class="stat-lbl">Observations Analyzed (Cleaned Rows)</div>
  </div>
  <div class="stat-box">
    <div class="stat-val">{{ results.stats.temperature_stats.mean }} &deg;C</div>
    <div class="stat-lbl">Mean Effluent Temp (Median: {{ results.stats.temperature_stats.median }} &deg;C)</div>
  </div>
  <div class="stat-box">
    <div class="stat-val">{{ results.stats.cooling_rate_stats.mean }} &deg;C/hr</div>
    <div class="stat-lbl">Mean Cooling Rate (Median: {{ results.stats.cooling_rate_stats.median }} &deg;C/hr)</div>
  </div>
</div>

<div class="card" style="margin-top:20px;">
  <h2>Statistical Summary &amp; Engineering Interpretations</h2>
  <p class="muted">{{ results.stats.ddof_convention }} &bull; Temp Var: {{ results.stats.temperature_stats.var }} {{ results.stats.units.variance_temperature }} &bull; Rate Var: {{ results.stats.cooling_rate_stats.var }} {{ results.stats.units.variance_cooling_rate }} &bull; Pearson r (elapsed hr vs temp): {{ results.stats.correlation_elapsed_vs_temp.r }}</p>
  <div class="note-box"><strong>Descriptive &amp; Rate Finding:</strong> {{ results.stats.interpretations.descriptive }}</div>
  <div class="note-box"><strong>Distribution &amp; Spread Finding:</strong> {{ results.stats.interpretations.distribution }}</div>
  <div class="note-box"><strong>Outlier Assessment (IQR):</strong> {{ results.stats.interpretations.outliers }}</div>
  <div class="note-box"><strong>Association Finding:</strong> {{ results.stats.interpretations.correlation }}</div>
  <div class="note-box"><strong>Group Comparison Finding:</strong> {{ results.stats.interpretations.groups }}</div>
</div>

<div class="card" style="margin-top:20px;">
  <h2>Static Research Visualizations (3)</h2>
  <div class="grid-3">
    {% for g in results.visualizations.static_graphs %}
      <div>
        <h3 style="font-size:16px;">{{ g.title }}</h3>
        <img class="chart-img" src="{{ url_for('serve_static_output', filename=g.filename) }}" alt="{{ g.title }}">
        <p class="muted" style="font-size:13px; margin-top:6px;">{{ g.meaning }}</p>
      </div>
    {% endfor %}
  </div>
</div>

<div class="card" style="margin-top:20px;">
  <h2>Playable Data Animations (2)</h2>
  <p class="muted">Use the built-in Play / Pause controls inside each animation frame. Frame progression is explicitly labeled below.</p>
  <div class="grid-2">
    {% for a in results.visualizations.animations %}
      <div>
        <h3 style="font-size:16px;">{{ a.title }}</h3>
        <iframe class="anim-frame" src="{{ url_for('serve_animation_output', filename=a.html_filename) }}" title="{{ a.title }}"></iframe>
        <p class="muted" style="font-size:13px; margin-top:6px;"><strong>Frame Meaning:</strong> {{ a.frame_meaning }}</p>
      </div>
    {% endfor %}
  </div>
</div>
"""

ANALYSIS_TEMPLATE = """
<h1>Dataset &amp; Analysis View ({{ results.topic_id }})</h1>
<p class="muted">Unique Filter: <code>{{ results.filter_expression }}</code></p>

<div class="grid-2">
  <div class="card">
    <h2>Cleaning Summary</h2>
    <ul>
      <li>Raw rows loaded: <strong>{{ results.cleaning_summary.rows_before_cleaning }}</strong></li>
      <li>Duplicates removed: <strong>{{ results.cleaning_summary.duplicates_removed }}</strong></li>
      <li>Missing temperature values detected: <strong>{{ results.cleaning_summary.missing_temperature_values }}</strong></li>
      <li>Temperature / timestamp conversion failures: <strong>{{ results.cleaning_summary.conversions_recorded.temperature_conversion_failures }}</strong> / <strong>{{ results.cleaning_summary.conversions_recorded.timestamp_conversion_failures }}</strong></li>
      <li>Invalid physical temperatures flagged (&lt;0 or &gt;100 &deg;C): <strong>{{ results.cleaning_summary.invalid_values_flagged }}</strong></li>
      <li>Cooling-rate outliers flagged (1.5&times;IQR): <strong>{{ results.cleaning_summary.outliers_flagged_iqr }}</strong></li>
      <li>Rows excluded: <strong>{{ results.cleaning_summary.rows_excluded }}</strong></li>
      <li>Final cleaned rows: <strong>{{ results.cleaning_summary.final_row_count }}</strong></li>
    </ul>
  </div>

  <div class="card">
    <h2>Comparison Groups (By System ID)</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>System ID</th>
            <th>n</th>
            <th>Mean Temp (&deg;C)</th>
            <th>SD Temp (&deg;C)</th>
            <th>Mean Rate (&deg;C/hr)</th>
          </tr>
        </thead>
        <tbody>
          {% for grp in results.stats.group_comparisons %}
            <tr>
              <td>{{ grp.system_id }}</td>
              <td>{{ grp.n }}</td>
              <td>{{ grp.temp_mean_c }}</td>
              <td>{{ grp.temp_std_c }}</td>
              <td>{{ grp.rate_mean_c_per_hr }}</td>
            </tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  </div>
</div>

<div class="card" style="margin-top:20px;">
  <h2>Cleaned Data Preview (Top {{ results.preview_records|length }} Rows)</h2>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          {% for col in results.preview_columns %}<th>{{ col }}</th>{% endfor %}
        </tr>
      </thead>
      <tbody>
        {% for row in results.preview_records %}
          <tr>
            {% for col in results.preview_columns %}<td>{{ row[col] }}</td>{% endfor %}
          </tr>
        {% endfor %}
      </tbody>
    </table>
  </div>
</div>
"""

METHODOLOGY_TEMPLATE = """
<div class="card">
  <span class="topic-pill" style="color:var(--spidey-crimson); border-color:var(--spidey-red); background:#fdecee;">{{ topic_id }}</span>
  <h1>About &amp; Methodology</h1>
  <p><strong>Dataset Source:</strong> Uploaded archive <code>2026-12-05T04-41-00.547Z-download.zip</code> containing channel measurements, monitoring location records, and time-series metadata for effluent monitoring.</p>
  <p><strong>Processing Pipeline:</strong> (1) Load CSVs and verify columns; (2) Standardize numeric temperatures (&deg;C) and timestamps, computing elapsed hours and interval cooling rate &Delta;T/&Delta;t (&deg;C/hr); (3) Apply unique stream/system filter; (4) Remove duplicates, interpolate interior missing temperatures per system, flag out-of-range physical values and 1.5&times;IQR cooling-rate outliers; (5) Compute descriptive statistics, skewness, IQR, Pearson correlation, and group comparisons via NumPy; (6) Generate 3 static plots and 2 animations; (7) Render in protected Flask views; (8) Export CSV and JSON artifacts.</p>
  <p><strong>Limitations &amp; Paper Alignment:</strong> Observed associations do not establish causal thermal mechanisms without flow-rate and ambient energy-balance controls; statistical outliers are flagged rather than automatically discarded. Numerical outputs and figures match the accompanying IEEE research paper.</p>
</div>
"""


def create_app() -> Flask:
    base_dir = os.path.abspath(os.path.dirname(__file__))
    instance_dir = os.path.join(base_dir, "instance")
    data_dir = os.path.join(base_dir, "data")
    static_out_dir = os.path.join(base_dir, "outputs", "static")
    anim_out_dir = os.path.join(base_dir, "outputs", "animations")
    tables_out_dir = os.path.join(base_dir, "outputs", "tables")

    os.makedirs(instance_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)

    app = Flask(__name__, instance_path=instance_dir)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-in-production-secret-key")
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(instance_dir, 'users.db')}"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)
    login_manager = LoginManager()
    login_manager.init_app(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Please sign in to access protected research views."
    login_manager.login_message_category = "warning"

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    with app.app_context():
        db.create_all()

    cache_state = {"results": None, "error": None}

    def get_or_run_results(force_refresh: bool = False):
        stats_file = os.path.join(tables_out_dir, "statistical_results_ind03.json")
        if not force_refresh and cache_state["results"] is not None:
            return cache_state["results"]
        if not force_refresh and os.path.isfile(stats_file) and cache_state["results"] is None:
            try:
                res = run_full_pipeline(data_dir, static_out_dir, anim_out_dir, tables_out_dir)
                cache_state["results"] = res
                cache_state["error"] = None
                return res
            except PipelineError as exc:
                cache_state["error"] = str(exc)
                raise
        try:
            res = run_full_pipeline(data_dir, static_out_dir, anim_out_dir, tables_out_dir)
            cache_state["results"] = res
            cache_state["error"] = None
            return res
        except PipelineError as exc:
            cache_state["error"] = str(exc)
            raise

    def render_shell(body_tpl: str, title: str, **ctx):
        body_html = render_template_string(
            body_tpl,
            topic_id=TOPIC_ID,
            project_title=PROJECT_TITLE,
            logo_sm=build_spider_web_emblem(38),
            logo_md=build_spider_web_emblem(72),
            logo_lg=build_spider_web_emblem(220),
            **ctx,
        )
        return render_template_string(
            BASE_TEMPLATE,
            title=title,
            body=body_html,
            topic_id=TOPIC_ID,
            project_title=PROJECT_TITLE,
            logo_sm=build_spider_web_emblem(38),
            logout_form=LogoutForm(),
        )

    @app.route("/")
    def home():
        return render_shell(HOME_TEMPLATE, "Home")

    @app.route("/methodology")
    def methodology():
        return render_shell(METHODOLOGY_TEMPLATE, "Methodology")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        form = RegisterForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            existing = User.query.filter_by(email=email).first()
            if existing:
                flash("An account with that email already exists.", "error")
                return redirect(url_for("register"))
            user = User(email=email, role="viewer")
            user.set_password(form.password.data)
            db.session.add(user)
            db.session.commit()
            flash("Account created successfully. Please sign in.", "success")
            return redirect(url_for("login"))
        return render_shell(
            AUTH_TEMPLATE,
            "Sign Up",
            form=form,
            is_register=True,
            banner_title="Join Spider-Web IND-03",
            banner_desc="Register to access the protected effluent cooling rate analytics dashboard.",
            form_title="Sign Up",
        )

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        form = LoginForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            user = User.query.filter_by(email=email).first()
            if user and user.check_password(form.password.data):
                login_user(user)
                flash(f"Signed in as {user.email}.", "success")
                return redirect(url_for("dashboard"))
            flash("Invalid email or password.", "error")
        return render_shell(
            AUTH_TEMPLATE,
            "Sign In",
            form=form,
            is_register=False,
            banner_title="Welcome Back",
            banner_desc="Authenticate to inspect IND-03 effluent cooling statistics, plots, and animations.",
            form_title="Sign In",
        )

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        form = LogoutForm()
        if not form.validate_on_submit():
            abort(400)
        logout_user()
        flash("You have been signed out.", "info")
        return render_shell(LOGOUT_TEMPLATE, "Signed Out")

    @app.route("/dashboard")
    @login_required
    def dashboard():
        run_form = RunAnalysisForm()
        try:
            results = get_or_run_results(force_refresh=False)
        except PipelineError as exc:
            flash(f"Pipeline error: {exc}", "error")
            return render_shell(METHODOLOGY_TEMPLATE, "Dashboard Error")
        return render_shell(DASHBOARD_TEMPLATE, "Research Dashboard", results=results, run_form=run_form)

    @app.route("/run-analysis", methods=["POST"])
    @login_required
    def run_analysis_route():
        form = RunAnalysisForm()
        if not form.validate_on_submit():
            abort(400)
        try:
            get_or_run_results(force_refresh=True)
            flash("Pipeline executed and outputs refreshed successfully.", "success")
        except PipelineError as exc:
            flash(f"Pipeline execution failed: {exc}", "error")
        return redirect(url_for("dashboard"))

    @app.route("/analysis")
    @login_required
    def analysis_view():
        try:
            results = get_or_run_results(force_refresh=False)
        except PipelineError as exc:
            flash(f"Pipeline error: {exc}", "error")
            return render_shell(METHODOLOGY_TEMPLATE, "Analysis Error")
        return render_shell(ANALYSIS_TEMPLATE, "Dataset & Analysis", results=results)

    @app.route("/outputs/static/<path:filename>")
    @login_required
    def serve_static_output(filename: str):
        safe_path = os.path.join(static_out_dir, filename)
        if not os.path.isfile(safe_path):
            abort(404)
        return send_from_directory(static_out_dir, filename)

    @app.route("/outputs/animations/<path:filename>")
    @login_required
    def serve_animation_output(filename: str):
        safe_path = os.path.join(anim_out_dir, filename)
        if not os.path.isfile(safe_path):
            abort(404)
        return send_from_directory(anim_out_dir, filename)

    @app.route("/outputs/tables/<path:filename>")
    @login_required
    def serve_table_output(filename: str):
        safe_path = os.path.join(tables_out_dir, filename)
        if not os.path.isfile(safe_path):
            abort(404)
        return send_from_directory(tables_out_dir, filename, as_attachment=True)

    @app.errorhandler(404)
    def not_found(e):
        return render_shell(METHODOLOGY_TEMPLATE, "Not Found"), 404

    @app.errorhandler(500)
    def server_error(e):
        return render_shell(METHODOLOGY_TEMPLATE, "Application Error"), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)