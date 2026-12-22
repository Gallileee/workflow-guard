// Runs the scripts scripts/differential.py makes, the way actions/github-script does: the body of
// an async function with github, context, core, exec, require and process. Reads
// {"scripts": [...], "worlds": n} from stdin and writes, for each script, null (it doesn't parse)
// or what it did in each world: {fails, outputs}, or {endless: true}.
//
// A world decides what the evaluator can't know: what context.payload holds, whether API calls
// work, what the permission API answers and what a library does with a function it's given.
'use strict';

const AsyncFunction = (async () => {}).constructor;
const MAX_TICKS = 200;
class Stop extends Error {}

let current = null;
process.on('unhandledRejection', () => {
  if (current && !current.done) current.fails = true; // github-script's handler fails the step
});

// Writing a name nothing declares makes a global: the next script mustn't see it.
const known = new Set(Object.getOwnPropertyNames(globalThis));
function forgetGlobals() {
  for (const name of Object.getOwnPropertyNames(globalThis)) {
    if (!known.has(name)) delete globalThis[name];
  }
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

function text(value) {
  // @actions/core: toCommandValue
  if (value === null || value === undefined) return '';
  if (typeof value === 'string' || value instanceof String) return String(value);
  return String(JSON.stringify(value));
}

function world(n, state) {
  const pick = (...values) => values[n % values.length];
  const live = (f) => (...args) => {
    if (!state.done) return f(...args);
  };
  const core = {
    setFailed: live(() => { state.fails = true; }),
    setOutput: live((name, value) => { state.outputs[name] = text(value); }),
    info() {},
    warning() {},
    async group(name, fn) { return await fn(); },
  };
  const answer = async (value) => {
    if (n % 3 === 2) throw Object.assign(new Error('Server Error'), { status: 500 });
    return { data: value };
  };
  const github = {
    rest: {
      issues: { get: () => answer(pick({ state: 'open', labels: ['x'] }, { state: 'closed', labels: [] })) },
      repos: {
        getCollaboratorPermissionLevel: async () => {
          const permission = pick('none', 'read', null);
          if (permission === null) throw Object.assign(new Error('Not Found'), { status: 404 });
          return {
            data: { permission, role_name: permission, user: { login: 'stranger-1', permissions: { admin: false } } },
          };
        },
      },
    },
  };
  const context = {
    actor: 'stranger-1',
    eventName: 'issue_comment',
    repo: { owner: 'o', repo: 'r' },
    payload: {
      comment: { user: { login: 'stranger-1' }, author_association: 'NONE', body: pick('/go', 'hello', '') },
      flag: pick(true, false, undefined),
      n: pick(1, 0, 2),
      obj: pick({ a: 1 }, undefined, { a: false }),
      key: pick('a', 'b', 'c'),
      list: pick([1, 2, 3], [], [{ a: 1 }]),
    },
  };
  // What code that isn't followed may do with what it's given.
  const change = (value) => {
    if (Array.isArray(value)) value.push(9);
    else if (value && typeof value === 'object') { value.a = 9; value.ok = true; }
  };
  const library = {
    async run(fn, ...rest) {
      rest.forEach((value) => n !== 1 && change(value));
      if (typeof fn !== 'function') return change(fn);
      if (n === 0) return await fn(1, 2);
      if (n === 1) return undefined;
      await fn(3);
      await settle();
      return await fn(4);
    },
    on(fn) {
      if (typeof fn !== 'function') return;
      if (n === 0) setImmediate(() => { Promise.resolve().then(fn); });
      if (n === 2) fn(5);
    },
    wait: settle,
  };
  const require = (name) => {
    if (name === 'lib') return library;
    throw new Error(`Cannot find module '${name}'`);
  };
  const fakeProcess = {
    env: {},
    set exitCode(code) { live(() => { state.fails = code !== 0; })(); },
    exit(code) {
      if (!state.done) {
        if (code !== undefined) state.fails = code !== 0;
        state.exited = state.done = true;
      }
      throw new Stop('exit');
    },
  };
  return [github, context, core, require, fakeProcess];
}

// Ends the wait for a script whose promise never settles.
async function tooLong(state) {
  for (let i = 0; i < 1000 && !state.done; i++) await settle();
  state.endless ||= !state.done;
}

async function run(script, n) {
  const state = { fails: false, outputs: {}, done: false, exited: false };
  let ticks = 0;
  const tick = () => {
    if (++ticks > MAX_TICKS) {
      state.endless = true;
      throw new Stop('endless');
    }
  };
  const body = script.replaceAll('/*tick*/', '__tick();');
  const fn = new AsyncFunction('github', 'context', 'core', 'require', 'process', '__tick', body);
  current = state;
  try {
    const result = await Promise.race([fn(...world(n, state), tick), tooLong(state)]);
    // What github-script does with what the script returns.
    if (!state.done) state.outputs.result = text(JSON.stringify(result));
  } catch {
    if (!state.done) state.fails = true;
  }
  for (let i = 0; i < 6; i++) await settle();
  state.done = true;
  forgetGlobals();
  if (state.endless) return { endless: true };
  return { fails: state.fails, outputs: state.outputs };
}

async function main() {
  let input = '';
  for await (const chunk of process.stdin.setEncoding('utf8')) input += chunk;
  const { scripts, worlds } = JSON.parse(input);
  const results = [];
  for (const script of scripts) {
    try {
      new AsyncFunction('github', 'context', 'core', 'require', 'process', '__tick', script);
    } catch {
      results.push(null);
      continue;
    }
    const outcomes = [];
    for (let n = 0; n < worlds; n++) outcomes.push(await run(script, n));
    results.push(outcomes);
  }
  process.stdout.write(JSON.stringify(results));
}

main();
