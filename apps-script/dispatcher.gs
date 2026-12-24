/**
 * Precise two-hour dispatcher for the facebook-rss build.
 *
 * GitHub's own schedule drops most runs for this repository, so an
 * Apps Script time trigger dispatches the workflow instead and the
 * GitHub cron stays as a backup.
 *
 * Setup, once:
 * 1. Create a fine-grained GitHub token for geomack/facebook-rss only,
 *    with Actions read and write.
 * 2. In this Apps Script project, open Project Settings, Script
 *    Properties, and add GITHUB_TOKEN with that token as the value.
 * 3. Run setupTrigger() once and approve the permissions.
 * The token never lives in code or in the repository.
 */

var WORKFLOW_DISPATCH_URL =
  'https://api.github.com/repos/geomack/facebook-rss/actions/workflows/rss.yml/dispatches';

function dispatchRssBuild() {
  var token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) {
    throw new Error('GITHUB_TOKEN script property is not set');
  }
  var response = UrlFetchApp.fetch(WORKFLOW_DISPATCH_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2026-03-10'
    },
    payload: JSON.stringify({ ref: 'main', inputs: { action: 'refresh' } }),
    muteHttpExceptions: true
  });
  var code = response.getResponseCode();
  Logger.log('workflow_dispatch -> HTTP ' + code);
  // Older API versions answer 204, newer ones 200 with run details.
  if (code !== 200 && code !== 204) {
    throw new Error('GitHub dispatch failed: HTTP ' + code + ' ' + response.getContentText());
  }
}

function setupTrigger() {
  var triggers = ScriptApp.getProjectTriggers();
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === 'dispatchRssBuild') {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  ScriptApp.newTrigger('dispatchRssBuild').timeBased().everyHours(2).create();
  Logger.log('dispatchRssBuild trigger set: every 2 hours');
}
