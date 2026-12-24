# User guide

## First launch

For portable use, read and agree to END_USER_TERMS.txt before launching. The installer displays these terms during setup.

Start CastRec.exe from the installed or extracted portable directory. Use Authentication to connect your account in the system browser. Follow the official authorization page and return to the application. If authorization expires, reconnect. The advanced authentication options are available for supported alternative credentials.

Add a TwitCasting URL or account ID. Confirm the retrieved profile, enable automatic recording and start monitoring. Select a streamer to see live status, recording status, quality and recent history. A failed or unknown check does not mean the streamer is offline.

The installer and portable archive include the required media tools. Extract the entire portable archive before launching.

## Recordings

Use the streamer page to start or stop a recording manually. A stopped broadcast is not automatically recorded again, but a confirmed live broadcast can be started manually after the previous session finishes. Quality changes apply to the next recording. Open the recording folder or use Recording History to locate outputs.

Settings include the recording directory, output format, quality, reconnect limits and source retention. Reconnects can leave gaps in content even when video processing succeeds. Source segments are retained on failure. Keep the application open until shutdown is confirmed.

## Diagnostics

Open Diagnostics to review environment information and recent error codes. Search and filter entries, open the local log folder, or preview and export a bounded report. Share only information you have reviewed. Settings and history are stored separately from the program so upgrades preserve user data.

## Stream access

CastRec records accessible public live broadcasts with a compatible source.
Members-only, password-protected, paid or ticketed, and other restricted streams
are not supported, even with an active membership on the connected account.
OAuth is used for API access and is not passed to the recording worker.
Archived broadcasts are not supported. See the [FAQ](FAQ.md).

## Recording folders

Choose a writable folder on a local or removable drive, including Desktop,
Documents, Downloads, Videos or a custom location. Cloud-synchronized folders
are allowed. Syncing during recording can affect performance or cause conflicts,
so consider syncing after recording. CastRec checks access and available space
when saving settings. If a drive is disconnected, reconnect it or choose another
folder. Application data, runtime resources and protected system folders cannot
be used as recording destinations. Existing recordings are never moved by a
settings change.

## Understanding a recording

Best and worst follow compatible sources. With known heights, a numeric preference selects the highest height within the limit or the lowest if all exceed it. With only unmeasured named HLS sources, 360p prefers the lowest rank, 480p prefers medium when present, and other higher settings prefer the highest rank. Without medium, 480p also prefers the highest rank. These labels do not guarantee a resolution. CastRec does not upscale.

Look in History for the requested quality, selected source, segment dimensions, average frame rate, codec and average TS bitrate. File size and duration describe the output when available. Older entries may lack metadata. A gap warning still matters after successful processing.

At natural stream end, allow time for confirmation and processing. With retention off, CastRec removes only validated segments included in a verified, committed recording. Failed and uncertain sessions keep their sources.

## Background operation

Minimize and close have independent tray preferences. A notification explains the first hide when Windows permits notifications. Double-click the icon, use its Open action or launch CastRec again with the same data directory. Check the hidden icons area. Choose Exit safely to wait for active work before quitting.
