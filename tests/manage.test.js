'use strict';
/* Run: node tests/manage.test.js */
const assert = require('node:assert');
const { detectSource, verdictFor } = require('../docs/manage.js');

assert.deepStrictEqual(detectSource('https://www.facebook.com/BorisAkunin/'),
  { feed: 'facebook', source: 'https://www.facebook.com/borisakunin', label: 'Facebook · borisakunin' });
assert.strictEqual(detectSource('https://m.facebook.com/george.zotov.5/posts/123').source,
  'https://www.facebook.com/george.zotov.5');
assert.strictEqual(detectSource('facebook.com/profile.php?id=100012345').source,
  'https://www.facebook.com/profile.php?id=100012345');
assert.ok(detectSource('https://www.facebook.com/groups/123').error);
assert.ok(detectSource('https://example.com/someone').error);
assert.deepStrictEqual(detectSource('@prykhodkopolska'),
  { feed: 'telegram', source: 'prykhodkopolska', label: 'Telegram · @prykhodkopolska' });
assert.strictEqual(detectSource('https://t.me/s/murex77').source, 'murex77');
assert.strictEqual(detectSource('t.me/prykhodkopolska/635').source, 'prykhodkopolska');

assert.strictEqual(verdictFor({ name: 'A', error: null, found: 5, selected: 2, in_feed: 10 }).ok, true);
assert.strictEqual(verdictFor({ name: 'B', error: 'FACEBOOK_LOGIN_REQUIRED' }).ok, false);
assert.ok(verdictFor({ name: 'B', error: 'FACEBOOK_LOGIN_REQUIRED' }).text.includes('не отдаёт'));
assert.strictEqual(verdictFor({ name: 'C', error: null, found: 3, selected: 0, in_feed: 0 }).ok, false);
assert.strictEqual(verdictFor({ name: 'D', error: null, found: 3, selected: 1, in_feed: 0 }).ok, false);

console.log('manage.js tests OK');
