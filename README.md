# PhotoCollab

Label and date old family photos together. The people you invite sign in, add dates
("summer 1978" is fine), places, names and descriptions, and talk about the photos. They see their changes at once. The owner approves,
modifies or ignores each one, and only then is it final and written into the photo files.

The originals are never changed. PhotoCollab reads them from a read-only folder and
works on its own copies. Only photos that you put in the [import folder](#the-import-folder) are moved instead of copied.

## Install on TrueNAS

1. Create a dataset or folder for PhotoCollab's data, and give the `apps` user (568)
   permission to change it. The same user needs to be able to read your photo folder.
2. In **Apps > Discover**, open the three-dot menu and choose **Install via YAML**.
   Name it `photocollab`, paste [truenas-compose.yml](truenas-compose.yml), and change
   the two `/mnt/POOL/...` paths.
3. Open `http://your-server:8080` and create the owner account. **Do this before you make
   the site reachable from the internet**, because the first visitor becomes the owner.

Every change to `main` publishes a new image, `ghcr.io/ferretfritter/photocollab:latest`. [RELEASES.md](RELEASES.md)
says what each version brought, and the version is also a tag, such as `:0.7.0`, if you want to stay on one.
To run your own build instead, replace the `image:` line with `build:` and the path to this code.

On any other Docker machine, edit the two paths in `docker-compose.yml` and run `docker compose up -d --build`.

### Using an NVIDIA graphics card

Finding faces and learning what photos show can run on an NVIDIA graphics card (GPU). Without one, everything works the
same on the processor (CPU), only slower.

1. In TrueNAS, open **Apps > Configuration > Settings** and turn on **Install NVIDIA Drivers**. It is only there if
   TrueNAS sees a graphics card that it supports.
2. Edit the app. Change the image to `ghcr.io/ferretfritter/photocollab:gpu`, and add this below `volumes`, with
   `deploy` as far to the right as `volumes`:

   ```yaml
       deploy:
         resources:
           reservations:
             devices:
               - driver: nvidia
                 count: 1
                 capabilities: [gpu]
   ```

3. Open **Settings > System**. It says whether the GPU or the CPU is in use, and why if the GPU
   could not be used. The card is only used if it gives the same results as the CPU,
   and if it fails while it is working, the CPU takes over.

This image is about 3 GB larger, because it contains NVIDIA's libraries. It needs driver 525 or newer, or 570 for the
RTX 50 series. If the server has no working NVIDIA driver, the app does not start with these lines, so leave them out then.

When you put it on the internet, use a reverse proxy with HTTPS that sets
`X-Forwarded-Proto`, so that the sign-in cookie is only sent securely.

## Using it

- New photos are copied in at startup, every hour, and with **Check for new photos**.
  Exact duplicates are skipped.
- Photos that you put in the [import folder](#the-import-folder) are moved in by themselves, usually within half a minute.
- Users other than the owner see only what is shared with them. Use **Select** to put photos into an album,
  then **Album settings** to choose who sees it. To share every photo with someone, also the ones added later, tick
  **All photos** for them under **Users** in the settings.
- Users can make their own albums from photos they can see: **Select**, then **New album**. The owner sees these too, and
  can show them to others. An album that a user made never gives anyone a photo that is not shared with them. When
  its maker changes it, the others do not see it until the owner saves its **Album settings** again.
- To choose several photos, hold Command on a Mac, or Ctrl on Windows and Linux, and click them. With Shift, a click
  chooses everything in between. **Select** does the same without a key.
- While photos are selected, the details show what can be done with all of them together: date, place, album, downloading
  and deleting. **Cancel selection** above the photos brings back the details of one photo.
- The slider at the bottom right of the photos makes the thumbnails smaller or larger. Each browser remembers its size.
- The details of a photo always keep their place beside the photos, so that the thumbnails do not move when you choose a
  photo or let go of it. Drag the line between them to change the size, or double-click it to fit the details to the
  photo. Each browser remembers it.
- The owner can drag a photo out of the browser to the desktop or a folder, which saves the full-size file. In Safari and
  Firefox, let the pointer rest on the photo for a moment first. An enlarged photo has to be zoomed out with **Fit**. **Download Full Quality** in the details does the same.
- Everyone can use **Download Full Quality**, for the photos they may see. It always gives the full-quality file. For other users
  the notes about people are left out of it. With several photos or videos selected, the same button saves all of them in one zip
  file, which has each file in full quality. A file that could not be read is listed in `Not included.txt` in it.
- Below an enlarged photo is a bar to zoom in. **100%** shows every pixel, and **Fit** the whole photo. While the photo is
  larger than its room, drag it with the mouse to move around. A double click or a pinch on a trackpad also zooms.
- **Changes to review** holds every photo and album that a user changed. Choose **Approve**, **Modify** or **Ignore** for each
  change. What you decide about a photo can be undone from the message that follows it, or later in the
  [history](#history-and-undo). See
  [What users change](#what-users-change).

### The import folder

For photos that are not in your photo folder, there is a folder to drop them in. PhotoCollab **moves** them into its library,
so they are gone from the import folder afterwards. It can be used in two ways:

- Without any settings it is `import/` inside the data folder.
- To use another folder, connect it to `/import` in the compose file, below the other `volumes`, and restart the app. Give the
  `apps` user (568) permission to change it, not only to read it:

  ```yaml
        - /mnt/POOL/import:/import
  ```

  `IMPORT_DIR` chooses another path than `/import` inside the app, if you need that.

What happens to each file:

| | |
| --- | --- |
| A new photo | Moved in once it has stayed the same for some seconds, so that a file that is still being copied is not taken. It leaves the import folder only after PhotoCollab's copy is complete, on disk and in the database. |
| The same photo as one that PhotoCollab has, also in **Recently deleted** | Put in `Not imported/Already in PhotoCollab` inside the import folder |
| A photo that you deleted for good before | Put in `Not imported/Deleted for good before` inside the import folder |
| A photo that cannot be read, or that PhotoCollab is not allowed to move | Stays where it is, and is listed under the problems with files, with the reason |
| Any other file, such as a video | Stays where it is |

Folders inside the import folder work too, and dates in their names are used as described under [Dates](#dates). A folder that was
emptied is removed about a minute after the last file or folder arrived in the import folder, so that nothing is removed while you
are still copying. Hidden files that computers make, such as `.DS_Store` and `Thumbs.db`, go with it. **Nothing in `Not imported` is ever deleted by PhotoCollab**, so empty it when you like.

After a move there is **no untouched original**, as there is for photos in the photo folder. PhotoCollab's file in `library/` is
the only one, and approved changes such as dates and names are written into it. The picture itself is not changed. Deleting
such a photo for good really removes it, and the app says so first. Keep your own copy if you want one, and
[back up](#backups) the data folder. Do not use the photo folder itself as the import folder.

### Changes to many photos

Setting the place or date of many photos, editing a place, renaming a person, naming a face everywhere and
deleting for good are done by the server. You can go on or close the page, and it also goes on after a restart. The lower
left shows how far it is, with **Stop**, and then for ten seconds what was done, with **Undo** where that is possible. After
that it can be undone in the [history](#history-and-undo). If something goes wrong with a photo, the others are still done,
that message stays until you close it, and **Why?** says which photo it was and lets you try again.

With an exact day for many photos, each one keeps the time it has, unless you enter a time for all of them.

### Deleting photos

The owner can delete a photo with **Delete photo** below its details, or many with **Select** and **Delete**. They go to
**Recently deleted** in the left pane, and stay there until they are restored or deleted for good. Nothing is removed by
itself after some time. Restoring brings back everything that was known about a photo, also its albums.

**Delete for good** removes PhotoCollab's copy and everything known about it. The original stays in the photo folder, as
always, but a photo from the import folder has no other copy. PhotoCollab remembers it, so it is not copied in again, also not under another name.

### History and undo

**History**, at the lower left and in the menu under your picture, lists what was done and who did it, the newest first. The owner sees what
everyone did and can choose one person. Other users see only what they did themselves.

**Undo** puts back what that one action changed, however long ago it was, also in the photo files. What was changed again since
then is kept as it is now. If that is all of it, nothing is undone, and you read what was changed later if PhotoCollab can tell.
An undo is in the list too, so it can be undone as well. The owner can undo nearly everything that they did, also combining two
people. Deleting for good, a face that was taken back, and changes to users and their settings cannot be undone there. What
another user changed is answered in **Changes to review**, and that answer can be undone. Users can undo what still waits
for the owner.

PhotoCollab keeps who did what and when, for the owner and all other users, with how it was before and after. It does so since
version 0.9.40, in the tables `actions` and `history` of `photocollab.db`. Messages and accounts are not shown in the list.
Of a photo that was deleted for good, only its file name stays there, and who did what to it and when. Passwords,
profile pictures and the text of messages between users are not kept.

### User activity

**User activity**, in the menu under the owner's picture, shows who visits PhotoCollab. Only the owner can see it. It has the number of
sign-ins and visits, how long people stayed, the photos that were looked at, talked about and changed most, and a page for each user.

While a page is on the screen and being used, it tells the server so every half minute, and which photo is open. After five
minutes without a key, a click or a moving pointer it stops, unless a video plays. After a break of half an hour it is a new visit. A
photo counts once for each visit, when it was open for two seconds. This is kept in the tables `visits` and `looks` of
`photocollab.db`, since version 0.9.78, and stays on your server. Messages between users are not counted.

### Accounts

Your round picture at the top right opens a menu with dark or light mode, your settings and **Sign out**.
In the settings everyone can set their names, email address, picture and password. Pictures are cut to a small
square, and nothing else in the uploaded file is kept.

**Photo details** there chooses where the date, place, people and comments of a photo are shown: to the right of the
photos, or below them with the fields side by side. Everyone chooses this for themselves.

The owner also gets **Users** there, to add people and choose for each one whether they see all photos or
only some albums, and whether they can change dates, places, names and descriptions, comment, and make their own albums. Others see someone's first and last
name, or the username while those are empty. Only that person and the owner see the rest.

**Remove access** keeps someone out until you give it back. **Delete user** is for good: their password, email address,
middle name and picture are deleted, and what they did stays under their name. You are asked whether to delete their
comments and replies, and their messages, as well. What others answered stays.

**Ask for a new password at their next sign-in**, under **Signing in** of each user, lets someone in with the password they have
only after they choose another one. You can also tick it when you add a user or set a new password for one, so that nobody
keeps using a password that you know. Where they are signed in already, they stay signed in until they sign out.

### Forgotten passwords

Passwords are kept in a scrambled form that cannot be turned back, so nobody can look one up. With **Forgot password?** on the
sign-in page, someone enters their exact username or email address to get a link that sets a new password. PhotoCollab
emails the link if it can. Otherwise the owner sees a number on the account button and **Forgot their password** in the left pane, and passes a link on.
A user who has no email address in their account always goes through the owner.

To let PhotoCollab send the email, add these to the settings of the app on your server and restart it:

| Setting | What it is |
| --- | --- |
| `SMTP_HOST` | The mail server, such as `smtp.gmail.com` for Gmail or `smtp.mail.me.com` for iCloud |
| `SMTP_PORT` | 587 if you leave it out. 465 also works. |
| `SMTP_USER` | The username for that mail server, usually your whole email address |
| `SMTP_PASSWORD` | Its password. Gmail and iCloud need an app password, which you make in your Google or Apple account. |
| `SMTP_FROM` | The address the email comes from. Only needed if it is not the same as `SMTP_USER`. |
| `APP_ADDRESS` | The address where people open PhotoCollab, such as `https://photos.example.com` |

**System** in the settings of PhotoCollab then has a button to send yourself a test. PhotoCollab sends no other email.

If the owner forgets their own password and email is not set up, **Forgot password?** writes a link for the owner to the log
of the app, which only someone who manages the server can read.

## What users change

A user who changes a date, place, name, description or event, or an album they made, sees that as done at once, on every page.
For everyone else nothing changes yet: other users see that the change waits, and the owner finds it under
**Changes to review**. Nothing is written into a file before the owner approves.

- **Approve** makes the change final for everyone.
- **Modify** lets the owner correct it first. For an album or event, the owner can also take over only some of the photos.
- **Ignore** leaves everything as it was.

If the owner kept something else, the user sees that instead, with a short note that says so for 30 days. Until the owner
decides, the user can take a change back with **Undo**.

Comments, messages and new albums do not wait for the owner. Changes to an album and new events do.

### Messages

**Messages** in the menu under your picture is for writing to one person or to a group. A badge on your picture shows how many
new ones there are, without loading the page again. Everyone who can sign in can write to everyone else, and sees their names
for that. Anyone in a group can rename it, add people, and leave. People who are added see what is written from then on.

Only the people in a conversation can read it in the app, so the owner does not see those of others. The record of changes
says who sent a message and when, but not what it said. Messages are not encrypted in `photocollab.db`, so someone with access to
the server's files could read them.

## Descriptions and comments

The **description** of a photo is written into its file. The owner edits it. What a user writes replaces it
once the owner approves.

**Comments** are a conversation about one photo, like text messages. Everyone who can see the photo can read them. They
show at once and are never written into a file. An album has comments too, and **details** that describe it: open the album
and press **Details and comments**. The number on the account button says how many comments are new, and the
**Comments** page has every photo that people talked about. You can edit or delete your own comments, and the owner can
delete anyone's. Click the heading **Comments** to close the section and save space.

## Faces

PhotoCollab looks for faces in every photo by itself, on your own server, a fraction of a
second per photo. Nothing is sent anywhere, and no graphics card is needed, but [one can help](#using-an-nvidia-graphics-card).

- People are named only by their faces: click a face in a photo and say who it is.
- **Faces to name** lists people without a name, those in the most photos first. Naming a face names
  that person in every photo where they are recognized, and in new photos later. Undo takes it all back.
- If it is less sure, it asks, for example **Mary?**, and nothing is written until you agree. The green
  check says yes. The red x says no. No other name is suggested for that face then, and you can still
  type one.
- Matching is strict, because a wrong name is worse than a missing one. The same person can therefore be in the list more
  than once, for example as a child and as an adult. Give each the same name.
- **Settings > System > Clear all suggested faces** removes all these unsure names at once, to name faces by hand without
  them. Names that are already on a face stay. Photos added later can get suggestions, and **Suggest names again** brings
  the cleared ones back.
- Point at a face or at a name in the details to see which belong together.
- **Hide face boxes**, above an enlarged photo and below the small one in the details, takes the boxes and names off the
  photo to see small faces. Your browser remembers it until you press **Show face boxes**.
- In an enlarged photo, click a name on a frame to type another one, or to remove the name when you do not know yet who
  it is. The small **✕** on the corner of a frame removes a
  face that is not one, or that does not matter. The picture itself is not changed.
- If a face was missed, press **Draw a frame** below an enlarged photo and drag a frame around it. Type a name,
  or click anywhere else to save the face without one. **Look again**
  searches that photo harder, also for small, blurred and sideways faces, so it may also find things that are not faces.
  Faces that are there already, or that you removed, stay as they are. Both go ahead of the work on other photos.
- A name you gave or confirmed never changes by itself, not when faces are looked for again and not when someone else
  is named. Only you change it. The same goes for a face you removed.
- **Faces to confirm**, at the bottom of the **People** page, goes through the photos with unnamed faces one by one,
  those with a suggested name first. **Next** skips a photo until another time, and for a stranger, click
  **Who is this?** in the details and then **Don't ask again**.
- Naming or changing a face inside a photo changes only that photo, and the app never uses that face to
  name others. **Name in all photos instead** names it everywhere. Removing a person with **✕** is also for
  that photo only, and that face is not given the name again.
- The same person as a child and as an adult is often listed twice. Give both the same name.
- A user can name a face in the photos they see. Approving a name suggested on the
  **People** page names every photo, and one suggested inside a photo names only that photo.

Set `FIND_FACES` to `false` to turn this off. Then nobody can be named in photos that have no faces yet.

### Birth dates and ages

Click a person in a photo, or **Edit** beside the name on their page, to say when they were born. It can be
approximate. PhotoCollab then shows their age in every dated photo, and "not born yet" where the date
and the person do not fit.

In a photo without a date, click a person and enter how old they are. That sets the date, and shows the ages
of the others. Someone born on March 14, 1950 is 2 from March 1952 to March 1953, so the date is **1952 to 1953**.

Birth dates and ages are never written into photos. Users see them unless you turn off family details for them. They can
say how old someone is in an undated photo, which the owner approves like any other suggestion.

### The family tree

**Edit** beside the name on someone's page, or ✎ in the tree, says who their parents, children, partner and other relatives are. **Family
tree** in the left pane then shows everyone, with parents above their children and partners side by side. The face is from the
newest photo in which it is clear. Relatives who cannot be connected otherwise, such as a cousin without parents, get a dashed
line and are listed below the tree.

Users see the tree, birth and death dates and notes too, and can change them if they may make changes. Everything they change
waits for the owner, under **Changes to review**. They see everyone in the tree, but only faces from photos they can see.
To keep all of this from a user, open **Settings > Users** and untick **See the family tree, birth and death dates, and notes**.

#### Combine duplicates

If someone is in PhotoCollab twice, such as after an import, choose **Combine duplicates** on the Family tree page. It lists people
whose names and dates are alike, and you can search for anyone else. You see both beside each other and choose which one to keep.
The other one's photos and named faces move to that one, together with the relationships, dates and notes that only the other one
has. If both have a different date, you choose the right one. If they are related to the same person in different ways, the
relationship of the one you keep stays. The name is changed in the photo files too. The [history](#history-and-undo) can undo this.

A user can do this too, and it then waits for the owner under **Changes to review**.

#### Import a family tree

**Import a family tree** on the Family tree page reads a GEDCOM file (.ged), which Ancestry, MyHeritage and most family tree
programs can export. Versions 5.5, 5.5.1 and 7 work, but unzip a .gdz file first. It brings in names, birth and death dates,
parents, partners and children. Notes, places, marriage dates and pictures are not used, and nothing is written into photos.

You first see who was found in PhotoCollab, who is new and what would be added, and can correct that. Only what is still empty is
filled in, or made more exact. From a file with more than 500 people, only the family around the people you already have comes in,
unless you choose everyone. One import can add up to 2,000 people. The same page can undo it later.

What a user imports waits for the owner as one change, under **Changes to review**.

### People's details

Click a person in a photo, or **Details** on their page, to add a description and links that say exactly who
they are, such as their page in a family tree. They are written into every photo of that person, in the
background, and again when you change them. Users see them unless you turn off family details for them, and anyone
who gets a photo file can read them in it.

### Searching

The search box looks in names, places, comments, descriptions, dates and filenames, and also at what
the photos show. Type a thing or a scene, such as **pool**, **birthday cake** or **kids in the snow**.
The best matches come first. Photos found by what they show are a guess, so some will be wrong and
some will be missed.

Each new photo is looked at once, which happens on your server without a graphics card. Nothing is sent
anywhere or written into the photos. Set `FIND_CONTENTS` to `false` to turn this off.

### Events and the timeline

An event puts photos together that belong together, such as a wedding or a week at the lake. Choose **Select** above any photos,
click the ones you want, and choose **New event** or **Add to an event** in the right pane. **Events** in the left pane shows
all events as a timeline, the oldest first.

- An event is placed by the dates of its photos, or by a date you enter for the event. Events without any date come last.
- Nothing about an event is written into the photos, and no photo gets another date by it. If you entered a date for the event, a
  photo in it without a date shows **Use this date for the photo**.
- A photo can be in several events. Deleting an event leaves its photos as they are.
- Users who may change dates and names can make events and change all events they see, but only delete their own. This waits for
  the owner. They see only photos that they may see anyway, and an event only if it has one of those or they made it.

### Photos of the same event

Photos of one event are often spread over several boxes of scans. **Possible events**, a button on the Events page, shows
groups of photos from different boxes that look like one event, the surest first. Open a group, tick the photos that belong
together, and make an event of them or set their date or place. **Done** takes the group off the page, also if it was not one event. It only
comes back when another photo is found that fits it.

**Find similar photos**, below a photo in the right pane and in its right-click menu, does the same for one photo.
The link above the heading goes back to where you were. Other users have it too, for the photos they may see.

The box is the ScanCafe order in names such as `19591227-120100_s_sc_12abc_d1-2`, here `12abc`. For other names it is
the folder. Photos are compared by what they show and who is in them, and photos with dates more than a year apart are
never one event. How alike they must be follows from your own library: photos from different years that look alike show
how often that happens by chance. These are guesses, so look before you save. `FIND_CONTENTS=false` turns this off too.

## Files

Copies are in `library/` inside the data folder, as `yyyy/mm/yyyymmdd_hhmmss_source.ext`.
Photos without a date are in `library/Undated/`. If a name is taken, the next free second
is used.

### Dates

An approximate date is filed at the start of its period: summer 1978 becomes
`1978/07/19780701_000000_sc.jpg`. Winter, spring, summer and fall start in January, April,
July and October. A range such as 1960 to 1962 is filed under its first year.

When a photo is copied in, its date comes from its filename (`yyyymmdd_hhmmss`, or hand-made
names such as `19591227-120100_s_sc`, `19600600-JUN1960S10` and `1962 - dec`, where day `00` or
`01` means that only the month is known), then from its folders
(`yyyy/mm`, `yyyy`, `yyyy_yyyy` or names such as `19860800-San_Diego`). The date inside the file is
used when there is no other, or to add detail to one it agrees with. Scanners often
record the day of the scan there, so dates from 2000 on are ignored unless
`TRUST_EXIF_DATES` is `true`.

### Places

A place is a pin on the map, a name such as "Grandma's house", or both. The pin can come from an address, which is kept
beside the name. The coordinates are written into the photo, with the name, or the address if there is no name. Places used before are
offered first, with their name and pin, from the photos that person may see. A new pin comes from an
address, from a town in a list inside the app, or from coordinates.
Those can be typed or pasted the way maps, phones and GPS devices write them, such as `39.75895, -84.19161`,
`39°45'32.2"N 84°11'29.8"W` or `N 39 45.537 W 84 11.497`. **Open map** opens Google Maps at the pin, so that site then sees the coordinates.

An address is looked up online when you choose **Look up** or save it, not while you type. The app asks
[OpenStreetMap](https://www.openstreetmap.org/copyright) first and then, if it does not know the house and the address can
be in the United States, the U.S. Census Bureau, whose pins are estimated along the street. They get the address, the name
of this app and the internet address of your server, but nothing about the photos, people or place names. If neither finds
the address, or they cannot be reached, the address is kept and the pin goes in the middle of its town, and the app says so.

Set `ADDRESS_LOOKUP` to `off` to look nothing up online, or to the address of another
[Nominatim](https://nominatim.org) search, such as `https://nominatim.example.org/search`, to use that instead of
OpenStreetMap's. OpenStreetMap allows one request a second, so the app waits between them. Its data is
available under the [Open Database License](https://opendatacommons.org/licenses/odbl/).

**Find it on a map** opens a map to move around, for when nobody knows the address. Click the spot, or drag the pin.
An address that the place already has can stay with it, so this also puts right a pin that is not quite on the house.

With a key in `GOOGLE_MAPS_KEY` it is Google Maps, which also has satellite pictures. To get one:

1. In the [Google Cloud console](https://console.cloud.google.com/google/maps-apis), make a project and link a billing
   account to it. Google asks for a payment card. See [its prices](https://developers.google.com/maps/billing/pricing).
2. Enable the **Maps JavaScript API** and the **Maps Embed API**, then choose **Keys & Credentials**, **Create credentials** and **API key**.
3. Limit the key to those two APIs, and to **Websites** with every address at which people open PhotoCollab, such as
   `https://photos.example.org` and `http://nas.local:8080`. The key can be seen by everyone who signs in, so do not skip this.
4. Under **Quotas**, set a limit of map loads a day for the Maps JavaScript API, so that it stays within what is free. A budget only sends a warning.

The key also gives a **Satellite map** under the place of each photo with a pin, through the Maps Embed API, which
[is free](https://developers.google.com/maps/documentation/embed/usage-and-billing) however often it is shown. While it is
open, Google gets the coordinates of each photo whose details someone opens. Close it to send nothing.

Without a key the map to put pins on is from [OpenStreetMap](https://www.openstreetmap.org/copyright), with streets but no satellite
pictures. Either map comes straight to the browser, so Google or OpenStreetMap sees the internet address of whoever opens
it, the address of your PhotoCollab, and which part of the map they look at, but nothing about the photos. Set `MAP_TILES` to `off` to leave both maps out, or to the address of other tiles made
from OpenStreetMap, such as `https://tiles.example.org/{z}/{x}/{y}.png`.

**Find location** next to a photo's place asks [Claude](https://claude.com) where the photo was taken. It shows a summary
of what points to that place, how sure Claude is, a link to Google Maps and a map with the pin. Accept it, or put the pin
somewhere else and use that. Only the owner can ask, and nothing is saved to the photo until then.

With a key for Google Maps, as described above, it shows **Satellite** pictures with **Street View** beside them. Street
View opens facing the way that Claude thinks the photo was taken, to check the answer by eye. It is the one closest to
where the photographer stood, so it can be some way off, and years newer than the photo. Walk around in it, or drag the yellow
arrow on the map, and **Pin the photo here** when you found the spot. Google gets the coordinates, but not the photo.

Each time the window opens with Street View counts once at Google, however much you walk around. 5,000 a month
are free, and after that 1,000 cost $14 ([prices](https://developers.google.com/maps/billing-and-pricing/pricing), December 2026).
The **Street View** button turns it off. Without a key there are links to the same views in Google Maps.

To connect Claude:

1. Sign in to the [Claude Console](https://platform.claude.com/), add some credit and make an API key. This is paid by use.
   A Claude subscription, such as Pro or Max, cannot be used, because Anthropic does not allow that in other apps.
2. Set a monthly spending limit there, so that it cannot cost more than you want.
3. Set `ANTHROPIC_API_KEY` to the key in the settings of the app. It stays on the server, and browsers never get it.

Each time you ask, the photo (at most 2576 pixels wide or high, which is the most that
Claude looks at, and without the details in its file), its date and what you
typed go to Anthropic. Names, descriptions and filenames do not. If Claude finds an address, it is looked up as described
above, for a more exact pin. `CLAUDE_MODEL` chooses another model than `claude-opus-5-6`.

**Remove** next to a photo's place takes it off again, and **Select** then **Remove place** does that for many photos.
It also takes the coordinates and place names out of the app's copy, and later checks for photos do not bring them back.
Other users can suggest removing a place. The original keeps what it had.

**Ask Claude** under a photo answers other questions about it, such as what is written on a sign, and **Find date** next to
its date asks when it was taken. Claude says what in the photo points to that, such as cars, clothes or a stamp on the
border, and how sure it is. **Use this date** saves the date to the photo, and nothing is saved before that. Only the
owner can ask and see the answers. This uses the same key. Each question sends the photo, its date, your question and the
last six questions with their answers about that photo.

GPS coordinates and place names already in a photo are read when it is copied in. Photos
copied in by an earlier version are read once, at the next scan. A pin set by choosing a town is in the
middle of that town.

The town, state and country in the file are those of the address that was looked up. For any other pin they are those of
the closest town in the same state or country, and the town is left out if it is more than 10 kilometres away.

The **Places** page shows each place on a small map, drawn from outlines inside the app. They are from
[Natural Earth](https://www.naturalearthdata.com) and the U.S. Census Bureau, and rebuilt with `tools/build_maps.sh`.

Pins less than 100 metres apart are shown as one place, with the name that most of their photos have and the other names
below it. The photos keep their own names and pins. A pin in the middle of a town does not count for this, because
different addresses can have it.

The owner can use **Edit place** on a place to change its name or location in all its photos. A new location, such as an
address, moves the pin in every one of them. A new name alone leaves the pins as they are. With the name or location of
another place, the two become one.

Moving the mouse from left to right across a map shows the photos taken there, the oldest first.

Below them are the photos without a place. The owner sees them by the folder they came from, those with the
most photos first, and can set the place of a whole folder at once. Other users see their shared photos by year,
because folder names are only shown to the owner. **All photos** shows them all together instead.

The towns are from [GeoNames](https://www.geonames.org), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), and rebuilt with `tools/build_places.py`.

### What is written into a photo

Nothing is written until a change is approved or saved. Then the file gets:

| Detail | Tags |
| --- | --- |
| Date | `EXIF:DateTimeOriginal`, `XMP-exif:DateTimeOriginal`, and `XMP-photoshop:DateCreated` with only the parts that are known |
| Approximate date | The keyword `Approximate date: Summer 1978` in `XMP-dc:Subject` |
| Coordinates | `EXIF:GPSLatitude`, `EXIF:GPSLongitude` and the same in `XMP-exif` |
| Place name, or its address if it has no name | `XMP-iptcCore:Location` |
| Place name, address and town, each by itself | `XMP-iptcExt:LocationCreated`, in `LocationName`, `Sublocation`, `City`, `ProvinceState` and `CountryName` |
| Town, state and country, from the address or else from the pin | `XMP-photoshop:City`, `State` and `Country` |
| People | `XMP-iptcExt:PersonInImage`, and one entry each in `XMP-iptcExt:PersonInImageWDetails` with `PersonName`, `PersonDescription` and `PersonId` (the links) |
| Where each named face is | `XMP-mwg-rs:RegionInfo`, the face regions of the Metadata Working Group, with a name and a box for each face |
| Description | `XMP-dc:Description`, `EXIF:ImageDescription` |
| Source | `XMP-photoshop:Source` |

JPEG, PNG, TIFF, WebP, HEIC, GIF and BMP are supported. GIF gets only the XMP tags, and
BMP cannot hold any, so its details go in an `.xmp` file beside it.

MP4 and M4V videos get the same XMP tags, and also `Keys:CreationDate`, `Keys:Description` and `Keys:GPSCoordinates`, which phones
and other programs read. They are written in the background, because the whole file is made again. The pictures and the sound
stay exactly as they were. They are not converted, so whether one plays depends on the browser: H.264 plays in all of them.
Faces are not looked for in videos.

MKV videos cannot hold any of this, so their details go in an `.xmp` file beside them, and a downloaded MKV does not have them.
Safari cannot play MKV files and other browsers only play some, so PhotoCollab makes a second copy of each as an MP4, only to play
it in the page. H.264 and HEVC go into that copy as they are, and anything else, such as MPEG-2 from a DVD, is converted to H.264.
These copies are in `data/cache`, take about as much room as the videos themselves, and are made again if they are deleted.

What a file already said in `PersonInImageWDetails` is kept, beside or together with yours, unless you take that
person off the photo. Names in it are put on the photo when it is copied in, also without a face.

The same goes for boxes in `RegionInfo`. A box around the same face, or with the same name, is replaced by yours. Boxes are
measured in the photo as it is stored in the file, before its orientation tag turns it, which is how other programs read
them. Faces without a name are not written.

Setting a place replaces everything the file said about its place. Until then, that is left as it was.

## Restarts

PhotoCollab can be stopped at any time. Every photo is marked as done for each job by itself, so the next start carries
on where it was, and finishes or takes back the one change that was being made. Files that something went wrong with are
listed when you click the panel at the bottom left. They are tried again at every start, or with **Try again**.

## Backups

Everything that PhotoCollab knows and makes is in the data folder, the one behind `:/data` in the compose file:

| | What is in it | |
|---|---|---|
| `library/` | The full-size photos that you work on, with approved changes written into them. For formats that cannot hold these, there is an `.xmp` file beside the photo. | Keep |
| `photocollab.db` | Everything else: users, comments, replies, messages, albums, suggestions, faces, people, places, settings and the record of changes | Keep |
| `backups/` | A copy of `photocollab.db` for each of the last seven days that the app ran | Keep |
| `cache/` | Thumbnails and other small copies of the photos | Made again when needed |
| `import/` | Photos that wait to be moved in, if you use this as the [import folder](#the-import-folder) | Usually empty |

Photos that came from the import folder are only in `library/`, so they are lost if you lose this folder.

Two things are not in it: the originals in your photo folder, which PhotoCollab never changes, and the compose file, which has your
folders and any keys and email password you entered. Keep a copy of both.

**To back up**, stop the app, copy the whole data folder, and start the app again. While the app runs, a copy can miss changes
that are made at that moment. On TrueNAS, a snapshot of the dataset takes everything at one moment, so the app can keep
running, if the whole data folder is in that dataset. Copy the snapshot to another machine too, in case the disks fail.

**To restore, or to move to another server:**

1. Do not start PhotoCollab on the new server yet. Stop it on the old one, so that nobody makes changes there.
2. Copy the whole data folder to the new server, and give the `apps` user (568) permission to change everything in it.
3. Install PhotoCollab there with your own compose file, in the same version or a newer one. Change the paths before `:/data`
   and `:/photos`. Everyone signs in as before.

Your originals should have the same folders inside `/photos` as before. Without them, everything that was copied in still
works, and only new photos cannot be added.

**If only the database is damaged**, stop the app and move `photocollab.db`, and `photocollab.db-wal` and `photocollab.db-shm`
if they are there, out of the data folder. Copy the newest file from `backups/` into the data folder, name it
`photocollab.db`, delete the `cache/` folder, and start the app. What was done after that copy is lost, and a photo whose date
or source changed since then may be listed as missing, because its file has another name now. Photos that were moved in from the
import folder after that copy are still in `library/`, but PhotoCollab does not know them: copy those files to the import folder. A backup of the whole folder
does not have that problem, so use one if you can.

## Credits

Faces are found with [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
(MIT) and compared with [SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface)
(Apache 2.0), both from the OpenCV Zoo. The portraits in `tests/faces` are public domain, from NASA and
the White House.

Photos are compared with words by [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-256) from
Google (Apache 2.0), in the [ONNX version](https://huggingface.co/onnx-community/siglip2-base-patch16-256-ONNX)
by the ONNX Community.

The map to put pins on is shown with [Leaflet](https://leafletjs.com) (BSD 2-Clause), which is in
`photocollab/static/leaflet`.

## Development

Needs [uv](https://docs.astral.sh/uv/) and ExifTool.

```sh
uv run python photocollab/models.py models   # once, about 730 MB
uv pip install --no-deps --require-hashes -r requirements-claude.txt -r requirements-video.txt
uv run pytest -n 4
SOURCE_DIR=./photos DATA_DIR=./data uv run uvicorn photocollab.main:create_app --factory --reload
```
