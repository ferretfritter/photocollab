# Releases

The newest release is first. The version that is running is shown at the bottom of the app's settings.

## 0.9.78 (2026-12-31)

### New
- **User activity, a page that only the owner sees.** Open it in the menu under your picture, or from **Users** in the settings. It
  shows how often people signed in and visited, how long they stayed, which photos were looked at most, and who wrote comments
  and made changes. Choose the last 7 or 30 days, 12 months, or all time.
- Click someone's name to see only what they did, with their latest visits and the photos they look at most.
- Your own visits are left out, until you tick **Include me**.

### Good to know
- Visits, time and photos looked at are counted from this update on. Sign-ins and changes go back to version 0.9.40, and comments
  to the beginning.
- Time only counts while PhotoCollab is on the screen and being used. Someone who leaves the page open stops counting after five
  minutes.
- Messages between users are not part of it. If you delete a user, the record of their visits is deleted too.

## 0.9.77 (2026-12-31)

### New
- **MKV videos.** They are copied in, shown, commented on, dated, placed and downloaded like MP4 and M4V videos.
- Safari cannot play MKV files, and other browsers only play some. So PhotoCollab makes a copy of each one that plays in the page. If
  you open a video that has no copy yet, it goes first and starts to show by itself once it is ready. You can follow this in "What
  PhotoCollab is doing", under **Making videos ready to play**.

### Good to know
- MKV videos take about twice their size: the video itself, and the copy to play. A video from a DVD has to be converted, which can
  take a while. Most others only take moments.
- Downloads give the MKV as it was. Its date, place and description are not in it, because MKV files cannot be changed that way.
  PhotoCollab keeps them in a small `.xmp` file beside its copy of the video.
- **MKV files that are in your photo folder already are copied in after this update.**

## 0.9.76 (2026-12-31)

### New
- **Download several photos and videos at once.** Select them and choose **Download Full Quality** in the details. They are saved
  together in one zip file, each in full quality with its approved details. For one photo it is just the file.

### Changed
- **Everyone can select photos now**, because everyone can download those they see. Before, that needed permission to suggest
  changes or to make albums.

### Fixed
- Users could not download a BMP photo of someone with notes.

## 0.9.75 (2026-12-31)

### New
- **Ask for a new password at their next sign-in.** The owner can tick this for each user, under **Users** in the settings, and
  also while adding a user or setting a new password for one. The user signs in with the password they have, and then has to
  choose another one before they see anything. It is off until you tick it.
- Where someone is signed in already, they stay signed in and are asked after they sign out. To ask sooner, set a new password
  for them with the box ticked, which signs them out everywhere.

## 0.9.74 (2026-12-31)

### New
- **Videos in the left pane.** It shows only your videos, with how many there are. They also stay in All photos, between the photos
  of the same time. Users see the videos that are shared with them there.

## 0.9.73 (2026-12-31)

### New
- **Videos: MP4 and M4V.** They are copied in from the photo folder and moved in from the import folder like photos, and are shown
  between them with a play mark and their length. Click **Play** to watch one in the page, also from anywhere in it.
- Videos can have comments, a date, a place and a description, and can be put in albums and events and be downloaded, by the same
  people and with the same approval as photos. Dates, places and descriptions are written into PhotoCollab's copy of the video.
- **Videos that are in your photo folder already are copied in after this update**, which can take a lot of room. PhotoCollab cannot
  leave them out, so move those you do not want elsewhere before you update.

### Good to know
- PhotoCollab does not convert videos. If a browser cannot play one, such as some HEVC videos, it says so and offers the download.
- Faces are not looked for in videos, so people cannot be named in them yet.
- The day that a tape was copied to a file is not used as its date. The day that a phone or camera recorded a video is.

### Changed
- "Writing people into photos" is now called "Writing details into files", because it also writes into videos.

## 0.9.72 (2026-12-29)

### Changed
- **History says for every action who did it**, also for your own.
- The window "What PhotoCollab is doing" only shows work that is going on or that something went wrong with. What was done is only
  in **History**.

## 0.9.71 (2026-12-29)

### Changed
- **Previous and Next show the photo almost at once.** PhotoCollab now gets the photos on both sides, with their details, while you
  look at one. Several quick clicks on Next all count.
- **Going through the faces to name is faster**, also right after opening a photo. With many named faces, PhotoCollab compared all
  of them again at each step. Now it remembers the result until something changes.
- Going back to the photos, choosing one and opening other pages is quicker after you scrolled through thousands of photos.
- The family tree opens quickly the second time, if no relationships or birth dates changed. With thousands of relatives, every page is a bit
  quicker too.

## 0.9.70 (2026-12-29)

### New
- **History, with Undo for anything further back.** Click **History** at the lower left, or in the menu under your picture. It
  lists what was done, the newest first, with what changed and the photos it was about. The owner sees what everyone did, and can
  choose one person. Other users see only what they did themselves, and can undo what still waits for the owner.
- Undo there takes back only that one action. Whatever was changed again since then is kept. An undo can be undone as well.
- **Combining two people can now be undone**, and so can renaming a person and deleting an album or event.
- The history starts with version 0.9.40, because PhotoCollab did not keep what was done before that.

### Changed
- What was done with many photos is shown at the lower left for ten seconds and then goes away by itself. It stays while the mouse
  is on it. Work that is still going on stays, and so does a message about photos that could not be changed.

## 0.9.69 (2026-12-29)

### Changed
- **Naming a face now suggests everyone in the family tree**, also relatives who are not in any photo yet, such as those from an
  imported family tree. Choosing one names the face as that person in the tree. Users for whom you turned off family details only
  get the names from photos that they see.
- **After you name a face on its "Who is this?" page, you return to the faces to name**, at the place in the list where you were.
  Before, it opened the page of that person. "Don't ask again" returns there too, and the page has a link back to People.
- You can leave out a middle name while typing: "Mary Sm" also finds "Mary Anne Smith".
- The list shows up to 50 names instead of 8, and scrolls.

## 0.9.68 (2026-12-29)

### New
- **See how much time is left.** Click the work at the lower left to open "What PhotoCollab is doing". Everything there that is
  still going on now has an estimated time, such as "About 12 minutes left". This includes copying and importing photos, preparing
  pictures, finding faces, and your own changes to many photos.
- Work that waits says why: these jobs take turns, so photos that came in after a job had its turn are done in its next one. Its
  time includes the wait. If photos are still being copied in, their time is included as well.
- PhotoCollab measures how fast the last photos went, so it needs a few photos before it can say anything, also after a restart.
- **Files and storage.** The same window shows how many photos there are, how many of each type, such as JPG or TIFF, and how much
  storage everything takes: the photos in full size, each kind of thumbnail, the enlarged photos, the database and its daily
  copies. It also shows how much room is left on the disk.

### Changed
- **Preparing larger thumbnails and enlarged photos is several times faster on a server with many processor cores.** PhotoCollab
  prepares up to 16 photos at once instead of 2.

## 0.9.67 (2026-12-29)

### Changed
- Folders that PhotoCollab emptied in the import folder are removed about a minute after the last file arrived, instead of after an
  hour. As long as files are still being copied in, no folder is removed.

### Fixed
- An emptied folder is also removed if only hidden files that computers make are left in it, such as `.DS_Store` from a Mac, and if
  PhotoCollab was started again after it was emptied.

## 0.9.66 (2026-12-29)

### Changed
- **The import folder is much faster.** PhotoCollab now copies and looks at up to 16 photos at the same time, depending on the
  processor, instead of one after another. A photo still leaves the import folder only after PhotoCollab's copy is complete, on
  disk and in the database.
- **Finding faces should be faster on an NVIDIA graphics card.** The card had to get ready again for each size of picture, which
  can take longer than looking at it. Now it gets pictures of only two sizes, and more of them are prepared at once.

## 0.9.65 (2026-12-29)

### Fixed
- You can rename or combine people while other names are still being saved in photos. PhotoCollab puts the photos in line and goes
  on by itself, instead of saying "Names are still being saved in photos. Try again when that is done."
- The same goes for editing a place while its photos are still being saved.
- If you change the same name or place again before it is saved everywhere, all of its photos get the last one.
- Faces that are still waiting to be named get the new name when you rename that person meanwhile.

## 0.9.64 (2026-12-29)

### Changed
- **Ask Claude** opens with the cursor in the question box, so you can start typing right away.

## 0.9.63 (2026-12-29)

### Changed
- **Everything about a person in one place.** The buttons for birth date, death date, family, notes and renaming are gone from
  the top of a person's page. Choose **Edit** beside the name instead. It opens one small window with the name, birth and death
  dates, family, notes and links, and one Save button for all of it.
- Users who may change family details have the same window, without the name. What they change still waits for you, and you can
  answer each thing by itself.

## 0.9.62 (2026-12-29)

### New
- **Combine duplicates** on the Family tree page, for someone who is there twice, such as after importing a family tree. It lists
  people who may be the same, and you can search for anyone else. You see both beside each other and choose which one to keep.
- All photos and named faces of the other one move to the one you keep, also in the photo files. The relationships, dates and notes
  that only the other one has move too. If both have a different birth or death date, you choose the right one.
- You are warned if the two are in a photo together or are related to each other, because they may then be two people.
- Users who may change family details can do this too. They see it as done at once, and for everyone else it waits under
  **Changes to review**.

### Changed
- When you rename someone to a name that another person already has, you first see both and choose which one to keep. Before, the two
  were joined at once.
- When two people become one, both descriptions are kept. Before, only one of them was.

### Fixed
- A name that a user suggested for a photo follows when you rename that person, instead of bringing back the old name.

## 0.9.61 (2026-12-29)

### New
- **Make your own events.** Select photos that belong together, for example while you look through All photos, and choose
  **New event** or **Add to an event** beside them. You stay where you were, so you can go on looking for more.
- **Events** in the left pane now shows these events as a timeline, from the oldest to the newest. An event is placed by the
  dates of its photos, or by a date you enter for it. Events without any date are at the end.
- An event never changes a photo or its file. A photo can be in several events. Its details show which ones, and if the event has
  a date that you entered and the photo has none, one click gives the photo that date.
- The search box also finds photos by the name of their event.
- Users who may change dates and names can make and change events too. They see them at once, and for everyone else they wait
  under **Changes to review**, where you approve, modify or ignore them. Users only see the photos in an event that they may see
  anyway, and no events in which they may see none.

### Changed
- The groups that PhotoCollab finds by itself are now called **Possible events**. A button on the Events page opens them. Tick
  the photos that belong together and choose New event. Photos that are in the same event already are not suggested again.

## 0.9.60 (2026-12-29)

### New
- **Import folder**: photos that you put in it are moved into PhotoCollab by themselves, usually within half a minute. It is for
  photos that are not in your main photo folder. Without any settings it is `import` inside the data folder. To use another
  folder, connect it to `/import` in the compose file. **Settings > System** says which one is used.
- A file leaves the import folder only after PhotoCollab's copy is complete. A photo that PhotoCollab already has, or that you
  deleted for good before, is put in **Not imported** inside the import folder. Files that cannot be read stay where they are and
  are listed under the problems with files.
- Photos from the import folder have no original elsewhere, so PhotoCollab has the only copy. It warns you before you delete one
  for good.

### Fixed
- A photo is never filed over a file in the library that PhotoCollab does not know, such as after an older database was put back.

## 0.9.59 (2026-12-29)

### New
- **Import a family tree** on the Family tree page reads a GEDCOM file (.ged), which Ancestry, MyHeritage and most family tree
  programs can export. It brings in names, birth and death dates, parents, partners and children, so that nobody has to type them.
- Before anything is saved you see who in the file was found in PhotoCollab, who is new, and what would be added. You can say
  that two people are the same or not, for example that Grandma in your photos is June in the file, and leave people out.
- Only what is still empty is filled in, or made more exact. Dates and relationships that you entered before are kept.
- People with exactly the same name get a year behind it, because everyone in PhotoCollab has a name of their own.
- When a user imports a file, it waits for you as one change under **Changes to review**. You can approve or ignore all of it, or
  answer each change by itself.
- You can undo an import, right after it or later under **Import a family tree**. What was changed since then is kept.
- Notes, places, marriage dates and pictures in the file are not used, and nothing from it is written into photos.

### Changed
- Birth and death dates can now go back to the year 1000 instead of 1700.
- A wide family tree now opens where the oldest generation is.

## 0.9.58 (2026-12-29)

### New
- **Ask Claude** under a photo lets the owner ask anything about it, such as what a sign says or which years a car is from.
  You can go on asking, and the answers are kept with the photo. Only the owner sees them.
- **Find date** next to **Date taken** asks Claude when the photo was taken. The answer says what in the photo points to that,
  such as clothes, cars or a stamp on the border, and how sure Claude is. **Use this date** saves it to the photo, exact or
  approximate, and **Change it first** lets you correct it. Nothing is saved before that.
- Both use the same Anthropic key as **Find location**, and each question is paid from that account.

## 0.9.57 (2026-12-29)

### Changed
- On a phone, the **Browse** button at the top is now a small side panel icon instead of the word. It still opens the list of
  albums, years and people.

## 0.9.56 (2026-12-29)

### New
- **Family tree** in the left pane shows everyone whose relationships were filled in, with parents above their children and
  partners side by side. Each person has the newest photo in which their face is clear. Click someone to see their photos, or
  ✎ to change their family. The slider at the bottom makes the tree smaller or larger.
- Relatives without a line of their own, such as a cousin whose parents are not filled in, get a dashed line and are listed
  below the tree, and so are friends.
- **Users now see family details too**: the family tree, birth and death dates, ages in photos, and notes. They can also change
  them, if they may make changes. They see their changes at once, and nothing is final until you approve, modify or ignore it
  under **Changes to review**.
- You can turn this off for each user in **Settings > Users**, with **See the family tree, birth and death dates, and notes**.
  It is on for everyone at first, also for the users you have now.

### Changed
- The family tree shows a user everyone in it, also people who are only in photos that this user cannot see. Faces only come
  from photos they can see.

## 0.9.55 (2026-12-29)

### Changed
- People are now named only by their faces. **Tag person** for selected photos and **Add a person** in the details are gone.
  Click a face to say who it is. For a face that was not found, the owner can choose **Draw a frame around a missing face** in
  the details.
- Names that are already on photos stay, also those without a face, and the owner can still take them off with **✕**. Names
  without a face that users suggested before this version can still be approved or ignored.

## 0.9.54 (2026-12-29)

### New
- **Delete user** now asks whether to delete the comments and replies of that user as well, and their messages. Both are off
  until you tick them, and then these stay under the user's name as before. Deleted messages are also gone for the people who
  got them. What other people answered stays. This cannot be undone.

## 0.9.53 (2026-12-29)

### New
- You can **edit** your own comments on photos and albums. An edited comment says so.
- The owner can **delete** anyone's comments. Everyone can still delete their own.
- The **comments section can be closed** to save space, with a click on its heading. Closed, it still shows how many comments
  there are and how many are new. The browser remembers it.

### Changed
- Deleting a comment asks for confirmation first.
- **Download** under a photo is now called **Download Full Quality**.

## 0.9.52 (2026-12-29)

### Changed
- The information under a photo now shows the image size, the file size, the date and time it was added and modified, and
  where the original and the modified copy are.

## 0.9.51 (2026-12-29)

### Fixed
- Dragging the side bar with the details, or the line that resizes it, no longer highlights nearly the whole page. Text
  such as comments, descriptions and file names can still be selected and copied, and the selection now stays in the part
  of the page where you started.

## 0.9.50 (2026-12-29)

### New
- **Back** after **Find similar photos** and **Show in all photos**. A link above the heading, such as *Back to Summer at the
  lake*, returns to where you were: the same photo chosen, at the same place in the list, with the same search and order. If
  you went on from there to more similar photos, it goes back one step at a time. Choosing another page in the left pane
  takes the link away.

### Fixed
- If **Show in all photos** cannot load, the page now says so and has **Try again**.

## 0.9.49 (2026-12-29)

### New
- PhotoCollab makes a **copy of its database every day**, in the new folder `backups` inside the data folder, and keeps the newest
  seven. The database holds everything that is not in the photo files, such as comments, messages, users and albums.
- **Settings > System > Backup** says when the newest copy was made. The [README](README.md#backups) now has steps to back up,
  restore, and move to another server.

### Changed
- If the data folder has photos but no database, for example because only part of it was copied, PhotoCollab does not start
  and the container log says what is missing. Before, it started empty, and could copy the original photos over the ones that
  you worked on.

## 0.9.48 (2026-12-29)

### New
- **See a whole decade at once.** Click a decade in the left pane, such as 1960s, to see all its photos, with a heading for each
  year. The arrow in front of it opens the list of its years, to choose just one.

## 0.9.47 (2026-12-29)

### New
- **Delete user**, under **Users** in the settings, deletes someone for good. It asks first. They are signed out everywhere,
  and their password, email address, middle name and picture are deleted. What you approved, their comments, messages and
  albums, and their changes that still wait for you stay, under their name. Their username can be used again.
  **Remove access** is still there to keep someone out for a while.
- **Forgot password?** on the sign-in page. Someone types their exact username or email address, and gets a link to choose a
  new password. The link goes to the email address of the account if you [set up email](README.md#forgotten-passwords).
  Otherwise you see **Forgot their password** in the left pane, and send them a link yourself. Links work once and for a
  limited time, and the page never tells whether an account exists.
- **Create reset link** in the settings of a user makes such a link at any time, so that you need not know their password.
- The eye button beside a password shows what you type, wherever you enter one.
- **Create and copy a strong password** makes a password for someone when you add them or set a new one.

### Changed
- The username that someone signs in with is now easy to find: it is shown for each user in the list, and at the top when
  you open them, together with **Set a new password**. A password that is in use cannot be shown, because PhotoCollab only
  keeps a scrambled form of it that cannot be turned back.

## 0.9.46 (2026-12-29)

### New
- PhotoCollab has its own logo: the name, with the o of Photo and the C of Collab linked in color. It is at the top left and
  on the sign-in page, and the two linked letters are the icon on the browser tab.

### Changed
- The search field is now in the middle at the top of the screen. On phones and in narrow windows it has its own line below
  the name, and on a phone held sideways it stays next to the name.

## 0.9.45 (2026-12-29)

### New
- Users now see **their own changes at once**, as if they were final: the date, place, people and description of a photo, on
  every page and in searches. For you and for others nothing changes until you approve. Other users see that a
  change is waiting for the owner, and the user can take it back with **Undo**.
- **Changes to review** now has everything that users change, also in albums: a new name, new details, photos added
  or taken out, and deleting the album. For an album you can also approve only some of the photos.
- If you keep something else than a user entered, they see what you kept, with a short note that says so for 30 days.

### Changed
- The choices for each change are now **Approve**, **Modify** and **Ignore**.
- Changing an album always waits for your approval, also if only its maker sees it. An album that waits is no
  longer hidden from others: they see it as it was. Making a new album, comments and messages do not wait.
- Two users can enter the same name for a photo. Approving one answers both.

## 0.9.44 (2026-12-29)

### New
- **See exactly what went wrong with a file.** Click a problem to see which file it is about, what was not done, why, when
  it happened, what you can do about it, and the exact error. **Try again** and **Open photo** are there too. This works for
  the problems at the lower left, for photos that a change did not work for, and for messages about a change that could
  not be saved.
- The details of a photo now show the problems with its file, and an enlarged photo that cannot be shown says so.
- These are now listed as problems too: folders and files that PhotoCollab may not open, photos of which no picture can
  be made, and files whose date, place and people could not be read.
- If work in the background stops, you can click that message to see the error. You no longer need the container log.
- Only you see file names, folders and errors. Other users only read that something did not work, and why if it is known.

### Changed
- The details of a photo are now in this order: the photo with its buttons and file information, date, people, place,
  description, comments, source, and delete.
- Deleting photos asks for confirmation first. Deleted photos still wait in **Recently deleted**.

### Fixed
- If the date, place and people in new photos could not be read, the photos were copied without them and nobody was told.
  Now each photo is tried again by itself. One that still cannot be read is not copied, and is listed as a problem.
- A full disk, or a photo that is missing, now gives a clear message when you save a change, instead of "Something went
  wrong".

## 0.9.43 (2026-12-29)

### New
- **Messages**, in the menu under your picture. Write to one person or to a group, reply to a message, or delete your own.
  They show at once and need no approval.
- The number on your picture now counts new messages as well as new comments. It appears by itself, without loading the page again.
- Only the people in a conversation can read it. That also goes for the owner, who does not see conversations between others.
- Anyone in a group can name it, add people, or leave. People who are added see what is written from then on.
- The record of who did what says who sent a message and when, but not what it said.

## 0.9.42 (2026-12-29)

### New
- The **description** of a photo has its own box, above the comments. It is what is written into the photo.
- Users can **suggest a description**. It replaces the one in the photo once the owner approves it.
- **Comments** are now a conversation, like text messages. They show at once, need no approval and are never written into
  a photo. Reply to a message, or delete your own. Messages from others appear by themselves while you look at a photo.
- **Albums** can have **details** and comments too. Open an album and press **Details and comments**. Neither is written into photos.
- A number on your account button says how many new comments there are, and its menu leads to them. The new **Comments** page has
  every photo that people talked about, the newest conversation first.

### Changed
- Comments that waited for approval are now part of the conversation. Descriptions that came from approved comments stay in
  the photos.

## 0.9.41 (2026-12-29)

### New
- You can share **all photos** with a user, not only albums. Open **Users** in the settings, open the user and tick
  **All photos**. This includes photos added later, but not deleted ones. It is off for everyone until you turn it on.
- Users can make **their own albums** from photos they can see. They choose **Select**, click photos, and choose
  **New album**. They can rename, change and delete only the albums they made.
- You see every album and who made it, and **Album settings** lets you show it to others. An album that a user made never
  gives anyone a photo that you did not share with them.
- A new album needs no approval. When its maker changes an album that you showed to others, they do not see it until you
  look at it and save its **Album settings** again.
- **Make their own albums** in the settings of a user turns this off for that user. It is on for everyone at first.

### Changed
- Two people can each have an album with the same name.

## 0.9.40 (2026-12-29)

### New
- PhotoCollab now keeps a record of everything that you and the other users do: who did it, at what moment, and how things
  were before and after. That covers suggestions, comments, approvals, dates, places, names, faces, people's details,
  albums, users, deleting, undoing, downloading photos, and signing in and out. What PhotoCollab does by itself, such as recognizing a face,
  is kept apart from what people do.
- There is no page to see it yet. It is there so that a history and more ways to undo can be added later. The record
  starts with this version, so what was done before is not in it.
- After **Delete for good**, the record only says who did what to that photo and when, with its file name. What was known
  about the photo is taken out. Passwords and profile pictures are never in the record.

## 0.9.39 (2026-12-29)

### New
- Everyone can now use **Download photo** in the details, not only the owner. It always gives the full-quality file, however
  slow the connection is, and a download that breaks off can go on where it was. Users can only download photos they can
  see. The notes you wrote about people are left out of files that other users download.
- Larger thumbnails, which are used when the size slider is past the middle on a sharp screen, are now made for all photos
  ahead of time. The lower left corner shows this as **Preparing larger thumbnails**. After this update it runs once for
  the whole library, which can take a while and uses about 0.1 MB of disk space for each photo. New photos follow by themselves.
- What an enlarged photo shows is made ahead of time too, so that enlarging one for the first time is quick. The lower left
  corner shows this as **Preparing enlarged photos**. It comes after everything else, and uses about 0.3 MB for each photo.

### Changed
- A photo you click is marked at once, and its details follow. Until they are there, the details of the previous photo
  are dimmed and cannot be used, so that nothing is saved to the wrong photo.
- PhotoCollab sends much less over the internet to people outside your home. The pages are compressed and only fetched
  again after an update. An enlarged photo comes in the size that the screen can show, so phones often fetch a smaller one.
- An enlarged photo shows its thumbnail until it is loaded, and the next photo is loaded ahead, so that **Next** is quick.
- In Safari and Firefox, rest the pointer on a photo a little longer before dragging it to your computer. The full photo is
  then no longer fetched each time the pointer passes.
- Scrolling, selecting photos and saving something no longer draw all photos on the page again. This makes the most
  difference in long lists, such as All photos and Undated.
- Thumbnails take less work for the server, more photos are loaded ahead while you scroll, and browsers keep thumbnails for
  a month instead of a day.

### Fixed
- Clicking a photo could take seconds while larger thumbnails were being made for the photos around it.
- The first time that the Places page was opened after a restart, everything else could stand still for a few seconds.
- Clicking two photos shortly after each other could show the details of the first one.

## 0.9.38 (2026-12-29)

### New
- In **Find location**, the satellite map and **Street View** are now next to each other and move together. A yellow arrow
  on the map shows where Street View is and which way it looks. Walk around in Street View and the map follows. Drag the
  arrow, click the map, or move the map somewhere else, and Street View goes there.
- **Pin the photo here** puts the pin where you walked to in Street View. **Use my pin** then saves it to the photo.

### Changed
- The **Find location** window uses almost the whole screen, and the photo in it is much larger. Street View is right below
  the photo and shows things at the same size.
- Google counts Street View shown this way: each time the window is opened with it, not each step in it. 5,000 a month are free, and
  after that 1,000 cost $14. Turn it off with the **Street View** button, and the app remembers that in each browser.

## 0.9.37 (2026-12-29)

### New
- **Find location** can now show the place in three ways: **Map**, **Satellite** and **Street View**.
- **Street View** is shown beside the photo, in the same shape and size. Claude now also works out where the photographer
  stood, which way the camera pointed and how wide the photo is, and Street View opens facing the same way. So you can see
  for yourself whether Claude has the right place.
- It says how sure Claude is of the direction, when Google took its pictures, and how far they are from where the
  photographer stood. If Google has no Street View within a kilometre, it says that too.
- With your own pin near the spot, Street View opens there, facing the same thing. For photos that were already looked up,
  press **Ask again** to get the direction.
- This uses the same `GOOGLE_MAPS_KEY` and the same two Google services as before, and Google does not charge for
  Street View shown this way.

## 0.9.36 (2026-12-28)

### New
- The details of a photo with a pin now show a Google **Satellite map** of the spot, under **Place**. Move around and zoom
  in it, or press its heading to close it. The app remembers that in each browser.
- It uses the same `GOOGLE_MAPS_KEY` as the map to put pins on. The **Maps Embed API** has to be turned on for that key
  too, which is free however often the map is shown. The README has the steps.

## 0.9.35 (2026-12-28)

### Changed
- **Find location** now sends Claude a larger and sharper picture, made from the full photo instead of from the copy on
  the screen. It is as large as Claude can use, so that small signs and license plates are easier to read. For photos
  that were already looked up, press **Ask again**.

## 0.9.34 (2026-12-28)

### Changed
- With several photos selected, there is now one place to change them. The details show how many are selected, with small
  pictures of them, and everything there is for all of them: date, place, person, album and deleting. Before, the bar
  above the photos had some of these buttons too, and **Set place** in the details only changed one photo.
- The bar above the photos now only says how many are selected, with **Select all** and **Cancel selection**. It stays in
  sight while you scroll. On a phone, **Change these photos** in that bar opens the page with the changes.

### Fixed
- Selecting could not be ended when the last photo left the list, such as after giving the last photos under **Photos
  without a place** a place. Selecting now ends by itself then, and **Cancel selection** is always there.
- A photo that leaves the list is no longer counted as selected.

## 0.9.33 (2026-12-28)

### New
- Zoom in on an enlarged photo with the bar below it. **100%** shows every pixel of the photo, and **Fit** shows the
  whole photo again. A double click zooms in on that spot and back out, and so does pinching on a trackpad.
- While a photo is larger than its room, drag it with the mouse to move around. Face boxes and names follow, and you can
  also draw a frame around a small face while zoomed in. To drag a photo to your computer, press **Fit** first.

### Changed
- An enlarged photo and its buttons now always fit in the window, so the middle of the page no longer scrolls behind
  them. This works in both layouts, and also when you change the size of the details.

## 0.9.32 (2026-12-28)

### Changed
- The app now says **Users** instead of **Relatives**, in the settings and everywhere else it means the people who sign
  in. The family of someone in the photos is still called family.

### Fixed
- In the settings, the boxes for first, middle and last name no longer lie on top of the email address and the albums
  when you open a user. The same is fixed for **Your details** in your own profile.

## 0.9.31 (2026-12-28)

### New
- **Find location**, next to the place of a photo, sends that photo to Claude, the AI of Anthropic, and shows where it was
  probably taken: a short summary of what in the photo points to that place, how sure it is, a link to Google Maps, and a
  map with the pin. **Accept this place** saves it. If it is wrong, move the map and click the right spot, or type
  coordinates, and press **Use my pin**. Nothing is saved to the photo before that.
- **Ask again** lets you add something you know, such as "our trip to the coast". The last answer is kept, so looking at it
  again costs nothing.
- Only the owner can use this. It needs a key from the Claude Console, which is paid by use and apart from a Claude
  subscription. The button shows how to connect it, and the README has the details. Without a key nothing is sent.

### Changed
- **Open map** now opens Google Maps at the pin, instead of OpenStreetMap.

## 0.9.30 (2026-12-28)

### New
- Drag a photo out of the browser to your desktop or a folder to save it there. You get the full-size file with its own
  name and everything written into it, the same as **Download photo**. It works with the thumbnails, the enlarged photo
  and the small one in the details, one photo at a time. On a photo with face boxes, start beside a box.
- Chrome and Edge fetch the file when you drop it. Safari and Firefox load it while the pointer rests on the photo, so
  for a large photo wait a moment before you drag. The app says so if you were too quick.
- Like **Download photo**, this is only for the owner.

## 0.9.29 (2026-12-28)

### New
- The address field of a place now takes coordinates in every common way of writing them, also with degrees, minutes and
  seconds, such as `39°45'32.2"N 84°11'29.8"W`. Before, it only knew decimal numbers, such as `39.75895, -84.19161`. It
  shows where the pin goes, with **Open map** to check the spot before you save.
- **Find it on a map** also takes coordinates in its search box, and puts the pin there.

### Changed
- **Open map** opens close to the pin, at street level. For a pin in the middle of a town it still shows the whole town.
- A photo's place that has no address now shows its coordinates, and **Change** starts with them.

### Fixed
- Coordinates that cannot exist, such as a latitude of 95, now get a clear message instead of being saved as a name.

## 0.9.28 (2026-12-28)

### Changed
- The button **Leave the rest unnamed** (also shown as **Leave all unnamed** or **Leave unnamed**) is gone from
  **Faces to confirm**. **Next** still skips a photo until another time. For a stranger, click **Who is this?** in
  the details and then **Don't ask again**.

## 0.9.27 (2026-12-28)

### New
- Drag the line between the photos and the details to make the details wider or narrower. Double-click the line to fit
  them to the photo that is open, or to go back to the usual size when no photo is open. With the details below the
  photos, the same line changes their height. Each browser remembers the size.

### Changed
- The details of a photo now always keep their place, also when no photo is chosen, so that the thumbnails no longer
  move when you choose a photo or let go of it. Only the settings still use the whole width, and on a phone the details
  still have their own page.

## 0.9.26 (2026-12-28)

### Changed
- After you draw a frame around a face, a click anywhere else saves the face without a name, so that you can name it
  later. **Undo** takes it back. If you already typed something, the name box stays open, so that no name gets lost.

### Fixed
- The details of an open photo did not show what a task had changed in it until you opened the photo again.

## 0.9.25 (2026-12-28)

### New
- The details of a photo now show that you can add more about the people in it. A box below the names lists everyone you
  have not filled in anything about yet, and each name has a small arrow. Both open what is known about that person, with
  **Add** next to everything that is still missing.
- **Death dates**, exact or approximate, like birth dates. A photo dated after someone died says so instead of an age,
  which can help to find wrong dates.
- **Family**: say who someone's parents, children, spouse or partner, brothers and sisters, grandparents, aunts, uncles,
  cousins and friends are. It then also shows with the other person, who does not have to be in any photo.
- Only the owner sees death dates and family, and they are not written into the photos, the same as birth dates.

### Changed
- The description and links of a person are now called **Notes**. They are still written into that person's photos.

## 0.9.24 (2026-12-28)

### Changed
- Faces are matched more strictly, so that different people are mixed up less often. A face now has to look like the faces
  of a person one by one. Before, it was compared with a blend of them all, and the more photos someone had, the easier it
  was for a relative or a blurry face to be taken for them.
- The same person is now more often in **Faces to name** more than once, for example as a child and as an adult. Give each
  the same name.
- Names with a question mark, such as "Mary?", are only suggested for faces that look more like that person than before.
- When this version starts for the first time, it takes apart the groups of faces that were put together too easily.
  Names that are already on a face do not change, also not wrong ones that the app gave by itself.

## 0.9.23 (2026-12-28)

### New
- **Hide face boxes** takes the boxes, names and buttons off the faces in a photo, so that you can see small faces. The
  button is above an enlarged photo and below the small photo in the details. The boxes stay hidden on the next photos too,
  until you press **Show face boxes**. While they are hidden, pointing at a name in the details still shows whose face it is.

## 0.9.22 (2026-12-28)

### New
- Names complete themselves while you type. The first known name that starts with what you typed is filled in, and
  **Enter** takes it and saves it to the photo. This works everywhere you can type who someone is: on a face in the photo,
  in the details, on the People page, for several selected photos, and when you edit a suggested name.
- A list below the box shows up to eight names that fit, also by last name. Choose one with the arrow keys or a click, and
  press **Enter** to save it.
- To save a new name that is the start of a known one, such as Ann when there is an Anna, press **Backspace** to take off
  the added part, and then **Enter**.

## 0.9.21 (2026-12-28)

### New
- **Clear all suggested faces**, under **Settings > System**, removes all unsure names such as "Mary?" at once, so that you
  can type names without them. It asks first. Names that are already on a face do not change, and cleared names do not come
  back by themselves. Photos added later can still get suggestions, and **Suggest names again** brings all of them back.

## 0.9.20 (2026-12-28)

### New
- Point at a face in the photo and its name lights up in the details, or point at a name and its face lights up in the
  photo. This also works for faces that still need a name, and for names that relatives suggest.
- The small photo in the details now also has frames on faces with a name. They show while you point at the photo, and a
  click on one opens that person.

## 0.9.19 (2026-12-28)

### Changed
- Setting one exact day for several photos keeps the time that each photo already has. Enter a time only if all of them
  should get that one.

### Fixed
- With several photos selected, changing the date in the details of a photo changed only that photo. The button there now
  says how many photos it is for, and sets the date of all of them.

## 0.9.18 (2026-12-27)

### New
- The details of a photo can be shown below the photos instead of on the right, with the date, place, people and comments
  side by side. Choose it under **Settings > Your profile**. Everyone chooses for themselves, and starts with the details
  on the right as before.
- Hold Command on a Mac, or Ctrl on Windows, and click to choose several photos, without pressing **Select** first. The
  photo that was already chosen is included. Shift and a click then chooses everything in between.
- A slider at the bottom right of the photos makes the thumbnails smaller or larger, also on the People, Places and Events
  pages. Each browser remembers its size.

### Changed
- Large thumbnails use a sharper picture on high-resolution screens. It is made the first time it is needed, so photos can
  take a moment to appear then.

## 0.9.17 (2026-12-27)

### New
- Photos without a place can be shown in two ways: **By folder**, as before, or **All photos**, which puts them all in one
  list that you can sort and select from. The app remembers which one you used last.

## 0.9.16 (2026-12-27)

### New
- **Find it on a map**, below the address of a place, opens a map that you can move around. Click where the photo was
  taken, or drag the pin, for one photo, many photos or a whole place. Relatives can use it for their suggestions.
- A pin that is not quite on the house can be dragged there while the place keeps its address.
- With a key in the new setting `GOOGLE_MAPS_KEY` this is Google Maps, with satellite pictures. The README says how to
  get a key. Without one it is OpenStreetMap. `MAP_TILES` set to `off` leaves the map out.

### Changed
- A place with an address or a name no longer has "Near" and a town below it. It shows the address that you entered. If
  the address could not be found, it still says which town the pin is in the middle of.
- A pin without an address says "No address yet". Its address box is now empty, instead of saying "Near" and a town.
- A place whose name is really its address opens with that text in the address box, so saving it puts it right.

## 0.9.15 (2026-12-27)

### New
- **Events** in the left pane shows groups of photos from different boxes that look like one event. Open a group, tick the
  photos that belong together, and set their date or place or add them to an album in one go. **Set date** starts with the
  most exact date among them. **Done** takes the group off the page, and **Skip** leaves it for another time.
- **Find similar photos**, below the photo in the right pane and in the right-click menu, shows the photos most like it.
  It starts with those from other boxes that can be of the same date. **All** also shows the same box and other years.
- Photos are compared by what they show and who is in them. This happens on your server and changes nothing in the photos.

## 0.9.14 (2026-12-27)

### Changed
- A click in the left pane shows at once which page you chose, and a page that takes a moment says that it is loading.
- **Faces to confirm** moved from the left pane to the bottom of the **People** page. A button at the top jumps to it.
- **Not in an album** is gone from the left pane.

### Fixed
- **Faces to confirm** opens much faster in a large library, and so does going to the next photo there.

## 0.9.13 (2026-12-26)

### Changed
- After one **✕** on "Is this ...?", no other name is suggested for that face. You can type the name, or leave the face
  without one.

## 0.9.12 (2026-12-26)

### New
- Changes to many photos are now done by the server, so they finish when you close the page, and go on after a restart.
  This goes for editing a place, setting or removing places, setting dates, tagging and renaming people, naming a face in
  all its photos, deleting for good and undoing any of these.
- The lower left shows how far each change is. **Stop** leaves the rest of the photos as they are. A finished change
  stays there for a day with its **Undo**, also when you open the page again.

### Changed
- You no longer wait for a change to many photos. The box closes at once, and you can go on meanwhile.
- If one photo cannot be changed, the others still are. The lower left says how many could not, why, and lets you try
  those again.

## 0.9.11 (2026-12-26)

### New
- **Edit place** on a place changes its name, its location or both, in all its photos at once. The location can be an
  address, a town, a place used before or coordinates, and moves the pin in each photo. With the location of another
  place, the two become one. Undo takes it back.
- A place keeps its address apart from its name. The address decides where the pin is, and the name is only what you call
  it, so it can be anything or nothing. Places that you made before have their address as their name until you edit them.

### Changed
- On the **Places** page, pins less than 100 metres (330 feet) apart are one place, also when only some of them have a
  name or the names differ. The other names are shown below. This does not change the photos.
- The name and the address of a place are written into the photo in the fields that the IPTC photo standard has for each.
  The town, state and country are now filled in for every pin, from its address or else from where it is. This starts with
  places that you set or edit from now on. To do it for a place you already have, open **Edit place** and save.
- Each place also says which town it is near, so that places on the same small map can be told apart.

## 0.9.10 (2026-12-26)

### New
- The place of a photo can be a street address. The app looks it up online, at OpenStreetMap and the U.S. Census Bureau,
  and puts the pin there. Only the address is sent. If it is not found, the address is kept and the pin goes in the
  middle of the town. `ADDRESS_LOOKUP` turns the online lookup off.

### Fixed
- Saving a place that was typed but not chosen from the list no longer stops with an error when it is clear what it is.

## 0.9.9 (2026-12-26)

### New
- A wrong name can be taken off a face when you do not know yet who it is: click the name on the frame and then **Remove
  the name**, or click the person in the right pane. The frame stays and asks "Who is this?" again.

## 0.9.8 (2026-12-26)

### Changed
- Saving a name on a face no longer waits. The frame and the name are saved first. Recognizing a face that you drew, and
  writing the names into the photo's file, follow in the background, also after a restart. A name you typed stays as it is.

## 0.9.7 (2026-12-26)

### New
- **Look again** now shows on the photo that it is looking for faces, and then what it found, also when that is nothing.
  The panel at the bottom left shows it too.

### Changed
- After you draw a frame, you can type the name at once. The app recognizes the face meanwhile and offers a name if it
  knows one. **Cancel** takes the frame away again.
- **Look again** and **Draw a frame** go first. Finding faces in other photos and learning what photos show wait until
  they are done.
- An enlarged photo stays open when you click a frame, so the names on the frames stay there to click and type in.
- After the ✕ on a frame, you type the right name on the frame too, instead of in the pane on the right.

### Fixed
- In light mode, a name typed on a frame was white on white, so it could not be read.
- A click on the edge of a name on a frame did nothing. Now the whole label lets you type.
- When you had already said which face in a photo is someone, another face in that photo could still be given the same
  name by itself, or when that person was named on the **People** page. Now it is left for you to name.

## 0.9.6 (2026-12-26)

### Changed
- If the GPU cannot be used, **Settings > System** explains it in a plain sentence, with the error below it. A GPU that
  failed is tried again after a while, not only at the next start.

### Fixed
- With the `gpu` image, learning what photos show always fell back to the CPU, because the check of the GPU at the start
  used a far too large test picture. It could also briefly take more than 100 GB of the server's memory at every start.

## 0.9.5 (2026-12-26)

### New
- Photos can be deleted, one at a time with **Delete photo** below its details, or many with **Select** and then
  **Delete**. They move to **Recently deleted** in the left pane, where only the owner sees them. **Restore** brings them
  back with their names, dates, comments and albums. **Delete for good** removes them from PhotoCollab. The originals are
  never deleted, and deleted photos are not copied in again.
- The place of each named face is written into the photo file, with the name, as face regions that programs such as
  digiKam and Immich can read. Files of faces you named before are brought up to date by themselves, once. The box follows
  when you rename, correct or remove someone. Boxes that were in a file already are kept.

- **Draw a frame**, below an enlarged photo, adds a face that was not found: drag a frame around it and type the name.
  If the face is clear enough, it is recognized in other photos like any other.
- **Look again** searches that one photo harder for faces, also small, blurred and sideways ones, so it may also find
  things that are not faces. Faces that already have a name, that you drew or that you removed stay as they are. Both
  can be undone.

### Changed
- After a second **✕** on a suggested name, no more names are suggested for that face. It says **Who is this?** again,
  and you can still type a name.

## 0.9.4 (2026-12-26)

### New
- In an enlarged photo, the small **✕** on the top right corner of a frame removes that face from the photo, for example
  when it is not a face at all. If it had a name, the name is taken off the photo too. The picture itself stays as it
  is, the face is not found again, and it can be undone.
- Clicking a name on a frame lets you type the right one there, also for a face that already has a name.

## 0.9.3 (2026-12-26)

### New
- **Faces to confirm**, in the left pane, shows the photos with faces that have no name yet, those with a suggested name
  first. Press **Start** or click a photo, answer on the frames around the faces, and press **Next** for the next photo
  that needs an answer. **Next** without an answer skips a photo, and it stays in the list. **Leave unnamed** is for
  strangers, who are not asked about again. **Only suggested names** leaves out faces nobody was suggested for.

## 0.9.2 (2026-12-26)

### New
- In an enlarged photo, the frame around a face shows who it may be, such as **Mary?**, with the green check and the
  red x next to it. After a no, the next likely person is shown, if there is one. The answer is for that photo only.
- **Settings > System** always shows whether the GPU or the CPU is in use, with the name of the card, or the reason why
  it is not used.

### Fixed
- Names under the faces in an enlarged photo no longer cover each other or run off the side of the photo.
- After an update, the browser shows the new version at once instead of sometimes keeping the old one for a while.

## 0.9.1 (2026-12-26)

### New
- A place can be removed from a photo with **Remove** next to it, or from many photos with **Select** and then
  **Remove place**. Both can be undone. Relatives can suggest removing a place.

## 0.9.0 (2026-12-26)

### New
- When the app is not sure who someone is, such as **Mary?**, a green check says yes and a red x says no. After a no
  you can type the right name, and that name is not suggested for that face again. Inside a photo the answer is for
  that photo only, and on the People page it is for all photos of that face.

## 0.8.0 (2026-12-25)

### New
- Finding faces and learning what photos show can use an NVIDIA graphics card, with the image tagged `gpu`. The README
  says how to set it up. Without a card, or if it fails, the processor does the work as before.
- The details of what PhotoCollab is doing say whether each job runs on the GPU or the CPU.

### Changed
- Finding faces is faster on any server, because the next photo is prepared while the last one is looked at.

## 0.7.0 (2026-12-25)

### New
- On the Places page, moving the mouse from left to right across a place shows the photos taken there.
- The Places page shows the photos without a place, grouped by the folder they came from, so that a whole folder can
  get its place at once. Relatives see theirs by year and can suggest a place.
- Files that could not be copied, looked at or written are listed when you click the panel at the bottom left.
  They are tried again at every start, or with **Try again**.
- The version is shown in the settings, and every image also has its version as a tag.
- This list of releases.

### Changed
- Opening any photo view starts with nothing selected, and the right panel is only there while a photo is.
  Click a blank area beside the photos to close it.
- Naming or changing a face inside a photo changes only that photo. **Name in all photos instead** and the
  **People** page still name a face everywhere it is recognized.
- Clicking a named face in an enlarged photo shows that person beside it, where a wrong name can be changed.
- Updates download only what changed, instead of the whole app with its models.

### Fixed
- Being stopped at a bad moment could leave a recognized person without their tag, a photo with details in its file
  that the app did not know about, or a leftover file in the library. The next start now finishes or takes back
  what was going on.

## 0.6.0 (2026-12-25)

### New
- Birth dates, ages in dated photos, and dating a photo by how old someone is in it.
- A description and links for each person, written into the files of their photos.
- An account menu, with a name, email address, picture and password for everyone.
- The owner chooses for each relative whether they can suggest and comment.
- Places used before are offered first.

## 0.5.0 (2026-12-25)

### New
- The Places page shows each place on a small map.

## 0.4.0 (2026-12-25)

### New
- Dark and light mode, following the system or set with a button.

## 0.3.0 (2026-12-25)

### New
- People and Places have their own pages, and years are grouped by decade.
- A panel at the bottom left always shows what the app is working on, with details when clicked.
- The face being named is pointed out in each photo.

## 0.2.1 (2026-12-25)

### Changed
- People and Places can be folded away in the left pane.

## 0.2.0 (2026-12-25)

### New
- Faces are found and grouped, and naming one names that person in every photo.
- Places: read from files, suggested, approved and written into photos.
- Search by what photos show, such as "pool" or "birthday cake".
- Dates are read from folder names too.

## 0.1.3 (2026-12-25)

### New
- **Show in all photos** opens a photo among those around it.
- Ranges of years, such as 1960 to 1962.

### Fixed
- **Select all** selects the whole view, not only the photos loaded so far.

## 0.1.2 (2026-12-25)

### New
- Dates are read from hand-made names of scans, and photos nobody changed are filed again by them.

## 0.1.1 (2026-12-25)

### Fixed
- Looking for new photos says what it found, follows linked folders and tries blocked files again.

## 0.1.0 (2026-12-25)

The first release: copying photos in, albums shared with relatives, suggestions and comments, the owner's review,
undo, and approved details written into the copies of the photos.
