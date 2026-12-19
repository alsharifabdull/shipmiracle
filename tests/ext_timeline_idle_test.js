// The always-visible timeline (owner, 18 Dec 2026: "the timeline should be there"): the seven-dot rail is drawn on EVERY card, also when no change is open.
// Idle card with a playbook: a grey hollow rail (class `rail idle`, dots only, no aria-current), "No change in progress", "Last change: ..." when there is one, "Next:" and the typed-only Start a change button.
// Card with no playbook: the same grey rail with the same words (Brief Plan OK Build Test Review Done), the line "Type not set" and a button that only TYPES the interview command (never runs it).
// String-level checks of panel.html(); the real-browser checks (widths, light / dark / high contrast, no sideways scroll) are in tests/panel_timeline_ui_test.js; the typed route in tests/ext_timeline_route_test.js.
// Run: node tests/ext_timeline_idle_test.js
require('./shipmiracle_isolation').apply();
process.env.TZ = 'Etc/GMT-3';
const path = require('path');
const FIXED = Date.UTC(2026, 9, 30, 12, 0, 0); Date.now = () => FIXED;
const EXT = path.join(__dirname, '..', 'vscode-ext', 'shipmiracle-panel');
const F = require('./panel_v3_fixtures');
const { html } = require(path.join(EXT, 'panel.js'));
let fails = 0, total = 0; const check = (n, c, info = '') => { total++; console.log((c ? 'PASS ' : 'FAIL ') + n + (c ? '' : ' ' + String(info).slice(0, 400))); if (!c) fails++; };
const strip = h => String(h).replace(/<[^>]+>/g, ' ').replace(/&amp;/g, '&').replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/\s+/g, ' ').trim();
const one = (h, re) => { const m = h.match(re); return m ? m[0] : ''; };
const page = (projects, extra = {}) => html({ plan: { meters: [] }, guard: { on: true }, projects, ask: null, levelSwitch: { ok: true, why: '' }, ...extra }, {}).replace(/<style[\s\S]*?<\/style>/g, '').replace(/<script[\s\S]*?<\/script>/g, '');
const rel = (o = {}) => ({ last: { version: '1.0', date: '2026-10-12', tag: 'v1.0' }, working: null, since: { changes: 0, commits: 0 }, ...o });
const H = (id, title, status, closed, release) => ({ id, title, status, closed, release });
const hist1 = [H('CR-009', 'Arabic onboarding', 'delivered', '2026-10-11', '1.0')];
const T = (p, release, history, caps = { release: true }) => page([{ ...p, release, history }], { capabilities: caps });
const cardOf = h => one(h, /<div class="card [\s\S]*?<div class="foot">/);
const prim = h => (cardOf(h).match(/class="btn primary"/g) || []).length;
const railOf = h => one(h, /<ol class="rail[^"]*"[\s\S]*?<\/ol>/);
const words = h => [...railOf(h).matchAll(/<span class="rw">([^<]*)<\/span>/g)].map(m => m[1]);
const idleBlockOf = h => one(h, /<div class="tlidle"[\s\S]*?<\/div><\/div>/);

// ---- 1. a project with a playbook and no open change
const idle = F.mk('idle-app', 'software', { chatOpen: false });
let h = T(idle, rel(), hist1);
check('idle playbook card: the rail is drawn, with the class "rail idle"', /<ol class="rail idle"/.test(h), railOf(h).slice(0, 80));
check('idle rail: seven steps, all hollow grey (every step is s-next, none done, current, waiting or failed)', (railOf(h).match(/class="rs s-next"/g) || []).length === 7 && !/class="rs s-(done|cur|wait|fail|blk|skip)/.test(railOf(h)));
check('idle rail: no aria-current anywhere in it', !/aria-current/.test(railOf(h)));
check('idle rail words: Brief Plan OK Build Test Review Done', JSON.stringify(words(h)) === JSON.stringify(['Brief', 'Plan', 'OK', 'Build', 'Test', 'Review', 'Done']), JSON.stringify(words(h)));
check('idle rail: the screen-reader label names the steps', /<ol class="rail idle" aria-label="Steps: Brief, Plan, OK, Build, Test, Review, Done"/.test(h), one(h, /<ol class="rail[^>]*>/));
check('idle rail: dots only (no box or tint class on a step, no rail-wide state class other than idle)', !/class="rs s-(?!next)/.test(railOf(h)) && !/class="rail(?! idle")/.test(h.replace(/class="railw"/g, '')));
check('idle block: "No change in progress", then "Last change: CR-009 Arabic onboarding · done 11 Oct", then "Next: Start a change"', /^No change in progress Last change: CR-009 Arabic onboarding · done 11 Oct Next: Start a change$/.test(strip(idleBlockOf(h))), strip(idleBlockOf(h)));
check('idle block: the old words are gone ("No change finished yet", "Next: start a change (Brief)")', !/No change finished yet|Next: start a change/.test(h));
check('idle block: the Start a change button is the existing typed-only one (data-act tlcr, aria-label with the project)', /<button type="button" class="btn tlcr" data-act="tlcr" data-project="idle-app"[^>]*aria-label="Start a change in idle-app"[^>]*>Start a change<\/button>/.test(h), one(h, /<button[^>]*tlcr[^>]*>/));
check('idle: the card still has exactly one primary button and the release line and History are unchanged', prim(h) === 1 && /<div class="tlrel"/.test(h) && />History \(1\) </.test(h));
check('idle: the rail comes before the "No change in progress" block, and after the status line', h.indexOf('class="sub') < h.indexOf('<ol class="rail idle"') && h.indexOf('<ol class="rail idle"') < h.indexOf('No change in progress'));
h = T(F.mk('new-app', 'app', {}), { last: null, working: { version: '1.0', source: 'Xcode' }, since: { changes: 0, commits: 0 } }, []);
check('no change ever finished: the rail and "No change in progress" only, no "Last change" line, still Next: Start a change', /<ol class="rail idle"/.test(h) && /^No change in progress Next: Start a change$/.test(strip(idleBlockOf(h))), strip(idleBlockOf(h)));
h = T(F.mk('blog', 'content', {}), { last: null, working: null, since: { changes: 0, commits: 0 } }, []);
check('content type keeps its own words: Brief Plan OK Write Check Review Done', JSON.stringify(words(h)) === JSON.stringify(['Brief', 'Plan', 'OK', 'Write', 'Check', 'Review', 'Done']), JSON.stringify(words(h)));
h = T(F.mk('paper', 'research', {}), { last: null, working: null, since: { changes: 0, commits: 0 } }, []);
check('research type keeps its own words: Brief Plan OK Draft Check Review Done', JSON.stringify(words(h)) === JSON.stringify(['Brief', 'Plan', 'OK', 'Draft', 'Check', 'Review', 'Done']), JSON.stringify(words(h)));
h = T(F.mk('un-app', 'software', { state: 'working', chatOpen: true, dirty: 3 }), rel(), hist1);
check('unplanned work: the grey rail is there too, with Track as a change and no second command button', /<ol class="rail idle"/.test(h) && />Track as a change</.test(h) && (h.match(/data-act="tlcr"/g) || []).length === 1);
h = T(F.EXTRA.held, rel(), hist1);
check('a held project: the grey rail is there, no Start a change', /<ol class="rail idle"/.test(h) && !/data-act="tlcr"/.test(h));
h = T(F.mk('plan-app', 'software', { state: 'working', cr: [F.cr('CR-012', 'RTL fix', 'open', 'plan')], flow: F.run('planner', 'opus') }), rel(), hist1);
check('an open change is unchanged: a live rail (no idle class, aria-current on the step), no idle block', /<ol class="rail" /.test(h) && !/rail idle/.test(h) && /aria-current="step"/.test(railOf(h)) && !/tlidle/.test(h));
h = T(idle, rel(), hist1, { release: false });
check('control: with caps.release false the idle card keeps today\'s rail (no idle class, no idle block)', !/rail idle/.test(h) && !/tlidle/.test(h));

// ---- 2. a project with no playbook
const legacy = F.STATES.find(s => s.state === 'noplaybook').p;
h = page([legacy], { capabilities: { interview: true, release: true } });
check('no playbook: the grey rail "rail idle" with seven steps replaces the old 6-step row', /<ol class="rail idle"/.test(h) && (railOf(h).match(/class="rs s-next"/g) || []).length === 7 && !/class="tflow"/.test(h));
check('no playbook: the old words (Scope, QA) are gone; the words are Brief Plan OK Build Test Review Done', JSON.stringify(words(h)) === JSON.stringify(['Brief', 'Plan', 'OK', 'Build', 'Test', 'Review', 'Done']) && !/Team flow: scope/.test(h), JSON.stringify(words(h)));
check('no playbook: the line "Type not set" is under the rail and the rail has no aria-current', /Type not set/.test(strip(one(h, /<div class="tlidle[\s\S]*?<\/div><\/div>/))) && !/aria-current/.test(railOf(h)));
check('no playbook: the button is a standard button that only types the interview (data-describe start, mode, project), labelled', /<button type="button" class="btn tlset" data-describe="start" data-mode="(short|long)" data-project="legacy-app"[^>]*aria-label="[^"]*legacy-app[^"]*"[^>]*>[^<]+<\/button>/.test(h), one(h, /<button[^>]*tlset[^>]*>/));
check('no playbook: the card still has exactly one primary button (Open chat) and no Start a change', prim(h) === 1 && /data-primary="open"/.test(h) && !/data-act="tlcr"/.test(h));
check('no playbook: no "No change in progress" line (there is no change process without a type)', !/No change in progress/.test(h));
h = page([legacy], { capabilities: {} });
check('no playbook on an engine without the interview: same rail and line, the button falls back to the existing "Set up playbook" notice (data-act setup)', /<ol class="rail idle"/.test(h) && /Type not set/.test(strip(h)) && /<button type="button" class="btn tlset" data-act="setup" data-project="legacy-app"/.test(h), one(h, /<button[^>]*tlset[^>]*>/));
h = page([{ ...legacy, held: true }], { capabilities: { interview: true } });
check('no playbook and held: the rail and "Type not set", no button', /<ol class="rail idle"/.test(h) && /Type not set/.test(strip(h)) && !/tlset/.test(h));
h = page([{ ...legacy, state: 'working', agents: [{ type: 'builder', model: 'sonnet', mins: 3 }] }], { capabilities: { interview: true } });
check('no playbook and an agent working: the type button is disabled with the reason', /<button[^>]*tlset[^>]*disabled/.test(h), one(h, /<button[^>]*tlset[^>]*>/));

// ---- 3. safety of the two new strings and the page script
const hostile = { ...idle, name: 'x"><img src=x onerror=alert(1)>' };
check('a hostile project name is escaped in the idle block', !/<img src=x/.test(T(hostile, rel(), hist1)));
check('the page script sends the mode of the direct button (data-mode) and nothing else is added to the message', /dsb\.dataset\.mode/.test(html({ plan: { meters: [] }, guard: { on: true }, projects: [legacy], ask: null, levelSwitch: { ok: true, why: '' } }, {})));

console.log(fails ? `\nFAILED: ${fails} of ${total}` : `\nALL PASS (${total})`); process.exit(fails ? 1 : 0);
