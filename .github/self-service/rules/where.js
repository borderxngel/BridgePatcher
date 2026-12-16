// Tells people where a feature is in BridgePatcher and how to use it.
//
// - `/where <something>` in an issue, discussion or comment (anyone can use it)
//   lists the best matches: windows, tabs, settings and buttons, and for code
//   names (e.g. `/where build_efi`) the file and line in the source.
// - Questions like "where can I find the verbose option?", "how do I turn on
//   verbose mode?", "Wo finde ich die Update-Einstellungen?" or "Wie aktiviere
//   ich Verbose?" get an answer on their own, but only when a setting or button
//   matches clearly.
// - The best match comes with step-by-step instructions: which window and tab
//   to open, what to tick or click, and what happens after the change.
//
// The index comes from .github/scripts/self_service_index.py, built from the
// source on every run, so new settings show up without changing this file.

// Words that say nothing about which feature is meant
const STOP = new Set(`
a an the and or of to in on at for from with by is are was be it its this that these those there here my me we you your
i can could would should do does did how where what which who find found located location locate get go set turn
enable enabled disable disabled change toggle switch on off option options setting button buttons function feature features
thing app patcher bridgepatcher gui menu window screen please help need want use using about now still
wo ist sind finde finden ich kann man die der das den dem des ein eine einen einer und oder in im am an auf für mit
von zu zum zur gibt es bitte option einstellung einstellungen knopf schalter funktion fenster menü befindet sich
aktivieren deaktivieren aktiviere deaktiviere ändern ändere stelle schalte ein aus
einschalten ausschalten anschalten abschalten nutzen benutzen verwenden nutze benutze verwende bekomme mode modus
mac macs macos macbook imac mini air pro
`.split(/\s+/).filter(Boolean));

// "Where is ...?" and "How do I turn on ...?" questions, English and German.
// The group is the part that names the feature.
// For "how do I ..." the verb stays in the group: "revert root patches" names
// the button, while words like "turn on" or "enable" are dropped as STOP words.
const QUESTION_RES = [
  /\bwhere\s+(?:is|are|do|does|can|could|would|should|i)\b([^?\n]{0,150})/i,
  /\bhow\s+(?:do|can|could|should|would)\s+(?:i|you|we|one)\b([^?\n]{0,150})/i,
  /\bhow\s+to\b([^?\n]{0,150})/i,
  /\bwo\s+(?:ist|sind|finde|kann|stelle|schalte|aktiviere|deaktiviere|gibt\s+es|befindet)\b([^?\n]{0,150})/i,
  /\bwie\s+(?:aktiviere|deaktiviere|schalte|stelle|ändere|nutze|benutze|verwende|bekomme|starte|boote)\s+(?:ich|man)\b([^?\n]{0,150})/i,
  /\bwie\s+(?:kann|könnte)\s+(?:ich|man)\b([^?\n]{0,150})/i,
];
// The question is about turning something off
const OFF_RE = /\b(?:turn|switch)\s+(?:\S+\s+){0,4}?off\b|\b(?:disable|deactivate|hide|stop)\b|ausschalten|abschalten|deaktivier|\b(?:schalte|stelle)\b[^?\n]*\baus\b/i;
const COMMAND_RE = /^\s*\/where\s+([^\n]{1,150})$/im;

function stem(word) {
  return word.length > 4 && word.endsWith('s') ? word.slice(0, -1) : word;
}

function tokens(text) {
  return (text || '')
    // camelCase and snake_case names count as separate words
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .toLowerCase()
    .replace(/\bwi-fi\b/g, 'wifi')
    .split(/[^a-z0-9äöüß]+/)
    .filter(w => w.length >= 2 && !STOP.has(w) && !/^\d+$/.test(w))
    .map(stem);
}

function matches(word, list) {
  return list.some(t => t === word || (word.length >= 4 && t.length >= 4 && (t.startsWith(word) || word.startsWith(t))));
}

// 0..1+: how well an index entry matches the query words. `labelShare` is how
// much of the label the query names, `unmatched` how many query words matched nothing.
function score(entry, query, rawQuery) {
  const label = tokens(entry.label);
  const desc = tokens(entry.description);
  const path = tokens(entry.path.join(' '));
  let points = 0, labelHits = 0, unmatched = 0;
  for (const q of query) {
    if (label.includes(q)) { points += 3; labelHits++; }
    else if (matches(q, label)) { points += 2; labelHits++; }
    else if (matches(q, desc)) points += 1;
    else if (matches(q, path)) points += 1;
    else unmatched++;
  }
  const labelShare = label.length ? label.filter(l => matches(l, query)).length / label.length : 0;
  let result = points / (3 * query.length);
  // The whole label was named
  if (label.length && label.every(l => matches(l, query))) result += 0.3;
  if (entry.path.length === 0) {
    // An exact code name, e.g. "/where build_efi"; otherwise the app's own
    // windows and settings come before code
    const name = entry.label.split('.').pop().toLowerCase().replace(/^_+/, '');
    const exact = rawQuery.toLowerCase().split(/[^\w.]+/).some(w => w === name || w === entry.label.toLowerCase());
    result = exact ? result + 1 : result * 0.8;
  }
  return { result, labelHits, labelShare, unmatched };
}

// strict (questions asked without /where): the query has to name at least half
// of the label (all of it for a one-word query), and at most one of its words
// may match nothing
function search(index, rawQuery, { includeCode, minScore, limit, strict = false }) {
  const query = tokens(rawQuery);
  if (!query.length) return [];
  const pool = index.gui.concat(includeCode ? index.code : []);
  const ranked = pool
    .map(entry => ({ entry, ...score(entry, query, rawQuery) }))
    .filter(r => r.labelHits > 0 && r.result >= minScore)
    // A one-word question ("how do I update?") only counts when it is the whole label
    .filter(r => !strict || (r.labelShare >= (query.length === 1 ? 1 : 0.5) && r.unmatched <= (query.length >= 3 ? 1 : 0)))
    .sort((a, b) => b.result - a.result);
  if (!ranked.length) return [];
  // Keep only answers close to the best one
  const cutoff = ranked[0].result * 0.75;
  const seen = new Set();
  return ranked
    .filter(r => r.result >= cutoff)
    // The same button can be listed in two windows that lead to each other
    .filter(r => !seen.has(r.entry.label.toLowerCase()) && seen.add(r.entry.label.toLowerCase()))
    .slice(0, limit);
}

// The query as an inline code span, where nothing in it can turn into markup or a mention
function quote(rawQuery) {
  return '`' + rawQuery.replace(/[`\r\n]/g, ' ').trim().slice(0, 100) + '`';
}

// Step-by-step instructions for a window, setting or button
function steps(entry, { lib, off }) {
  const bold = t => `**${lib.escapeText(t, 80)}**`;
  const [, window, ...rest] = entry.path;
  const list = [];
  if (!window) {
    list.push(`Open BridgePatcher and click ${bold(entry.label)} in the main window.`);
  } else {
    list.push(`Open BridgePatcher and click ${bold(window)} in the main window.`);
    if (entry.control) {
      // Settings windows: tab, then section
      const [tab, section] = rest;
      if (tab) list.push(`Open the ${bold(tab)} tab${section ? `, section ${bold(section)}` : ''}.`);
    } else {
      // Other windows: each step is a button that opens the next one
      for (const button of rest) list.push(`Click ${bold(button)}.`);
    }
  }
  const label = bold(entry.label);
  if (entry.control === 'checkbox') {
    // "Turn Off Auto Updates" is ticked to turn something off
    const inverted = /^(turn off|disable|hide)\b/i.test(entry.label);
    const tick = inverted ? off : !off;
    list.push(tick
      ? `Tick ${label}${entry.warning ? ' and confirm the warning that appears' : ''}. Untick it again to undo the change.`
      : `Untick ${label}.`);
  } else if (entry.control === 'choice') {
    list.push(`Pick an option under ${label}.`);
  } else if (entry.control === 'spinctrl') {
    list.push(`Set the number next to ${label}.`);
  } else if (window) {
    list.push(`Click ${label}.`);
  }
  if (entry.after) list.push(entry.after);
  return list.map((step, i) => `${i + 1}. ${step}`);
}

function format(results, { lib, thread, context, rawQuery, auto, off }) {
  const blob = file => `https://github.com/${thread.owner}/${thread.repo}/blob/${context.sha}/${file}`;
  const source = entry => `[source](${blob(entry.file)}#L${entry.line})`;
  const lines = [];
  const [best, ...others] = results.map(r => r.entry);

  if (best.path.length) {
    lines.push(`🔎 **${lib.escapeText(best.label, 80)}**: ${best.path.join(' → ')}`, '');
    if (best.description) lines.push(`> ${lib.escapeText(best.description, 300)}`, '');
    lines.push(...steps(best, { lib, off }));
    for (const note of best.notes) lines.push('', `_Note: ${note}._`);
    lines.push('', source(best));
  } else {
    lines.push(`🔎 **Where to find ${quote(rawQuery)} in BridgePatcher**`, '');
  }

  const list = best.path.length ? others : [best, ...others];
  if (list.length) {
    if (best.path.length) lines.push('', 'Other matches:');
    for (const entry of list) {
      if (entry.path.length) {
        lines.push(`- **${lib.escapeText(entry.label, 80)}**: ${entry.path.join(' → ')} · ${source(entry)}`);
      } else {
        lines.push(`- \`${entry.label}\` (${entry.kind}) in [\`${entry.file}\` line ${entry.line}](${blob(entry.file)}#L${entry.line})` +
          (entry.description ? `: ${lib.escapeText(entry.description, 200)}` : ''));
      }
    }
  }
  lines.push('');
  lines.push(auto
    ? '_Answered automatically from the patcher\'s source. If this isn\'t what you were looking for, just say so; you can also ask again with `/where <what you\'re looking for>`._'
    : '_Found in the patcher\'s source. Settings marked "only shown on Macs it applies to" don\'t appear on every model._');
  return lines.join('\n');
}

module.exports = {
  name: 'Where is ... in the patcher?',
  events: ['issues.opened', 'issue_comment.created', 'discussion.created', 'discussion_comment.created'],
  search,
  async run({ thread, facts, lib, core, context }) {
    const index = facts.index;
    if (!index) { core.info('No feature index'); return; }
    const text = thread.comment ? (thread.comment.body || '') : `${thread.title}\n${thread.body}`;
    const id = thread.comment ? thread.comment.id : 'post';
    const marker = `<!-- self-service-where:${id} -->`;

    const command = text.match(COMMAND_RE);
    if (command) {
      const rawQuery = command[1].trim();
      const results = search(index, rawQuery, { includeCode: true, minScore: 0.3, limit: 5 });
      const body = results.length
        ? format(results, { lib, thread, context, rawQuery, auto: false, off: OFF_RE.test(rawQuery) })
        : `🔎 Nothing in BridgePatcher matches ${quote(rawQuery)}. Try other words, for example the name shown next to the checkbox or button.`;
      await thread.postOnce(marker, `${marker}\n${body}`);
      return;
    }

    // Questions asked on their own: only users, only clear matches
    if (thread.actorIsMaintainer) return;
    if (thread.labelNames().includes('bot-ignore')) return;
    for (const re of QUESTION_RES) {
      const m = text.match(re);
      if (!m) continue;
      // "where can I find the verbose option" -> "verbose option"
      const rawQuery = m[1].trim()
        .replace(/^(i|we|you|man|ich)\s+(find|get|see|turn|set|change|enable|disable|finden|einstellen)?\s*/i, '')
        .replace(/^(turn|switch)?\s*(on|off)\s+/i, '')
        .replace(/^(the|die|der|das|den)\s+/i, '');
      const results = search(index, rawQuery, { includeCode: false, minScore: 0.6, limit: 3, strict: true });
      if (!results.length) { core.info(`No clear match for "${rawQuery}"`); return; }
      const off = OFF_RE.test(m[0]);
      await thread.postOnce(marker, `${marker}\n${format(results, { lib, thread, context, rawQuery, auto: true, off })}`);
      return;
    }
  },
};
