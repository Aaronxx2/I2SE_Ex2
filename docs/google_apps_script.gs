/**
 * Google Apps Script Web App Webhook for live Google Sheets attendance sync.
 *
 * Setup (1 minute, no OAuth keys needed):
 * 1. Create a Google Sheet -> Extensions -> Apps Script.
 * 2. Paste this script and click Deploy -> New deployment -> Web app.
 * 3. Execute as: "Me", Who has access: "Anyone".
 * 4. Copy the Web App URL into the Lecturer Dashboard -> "Apps Script Google Sheets Webhook URL".
 */
function doPost(e) {
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheets()[0];
  if (sheet.getLastRow() === 0) {
    sheet.appendRow(["Session ID", "Session Title", "Timestamp", "Email", "Name", "Status", "Verification", "Source"]);
  }
  var data = JSON.parse(e.postData.contents);
  sheet.appendRow([
    data.session_id || "",
    data.session_title || "",
    data.checked_in_at || new Date().toISOString(),
    data.email || "",
    data.name || "",
    data.status || "",
    data.verified || "",
    data.source || ""
  ]);
  return ContentService.createTextOutput(JSON.stringify({ ok: true }))
    .setMimeType(ContentService.MimeType.JSON);
}
