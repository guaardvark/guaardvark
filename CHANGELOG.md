# Changelog

## Unreleased

- **Drag videos onto the timeline.** The Video Editor opens with a timeline along the bottom. Drag videos onto it from the Library or your computer, one or several, and a line shows where they land; a song goes under them. Drag a clip to move it, drag its edges to trim it, split it at the playhead (S), remove it with the X or Delete, and undo any of it. Play it before you make it. A take's ready clips can be dragged there too, next to footage you filmed. No take, picture, model or graphics card is needed.
- **The finished video plays as soon as it is made.** It opens in the Preview with Download and its place in the library, and the timeline says it is ready.
- **Finished videos keep your footage's size.** Make the video cuts from your original files. With mixed footage the video takes the size of the largest clip and the highest frame rate among them, and a clip of another shape, such as an upright phone video, is shown whole instead of being cropped. Colors now match the original files, and HDR footage from a phone comes out at its normal brightness instead of dark and flat. The Art Director's videos follow the same size and frame rate; they used to take the first clip's.
- **A song lies under your clips.** A song added to a cut used to cut every clip to the song's bars. It now plays under them with the clips' own sound, each with its own volume. Cut every on the Cut card still cuts to the music.
- **Describe the video.** On the Video Editor page, say who is in your video, where it is and what happens, and get a row of shots: a picture and a motion for each, the same people and places throughout, joined by cuts. Change any shot before anything is drawn. It is written on your computer by gemma4:12b, or by qwen3.5:4b without a large graphics card; if neither is installed, the button offers it and carries on when the download ends.
- **Cut between clips.** Right-click a picture in a take and choose Cut to this picture: the clip before it plays out and the video cuts, where every clip used to move into the next picture.
- **Image Edit is one workspace.** Your picture sits large in the middle, the tools are on the left, the settings of the tool you picked on the right, and every picture you made along the bottom. What a tool makes becomes the picture, ready for the next tool, and undo (Ctrl+Z) goes back to the one before. Rotate and flip are new here. The edit button in the picture viewer opens this page, and Save to library puts the result beside the original file or in its place.
- **Upscale on the Image Edit page.** Upscale sits beside Crop and Expand, with the same choices and the same result as the Upscaling page, which stays as it is. It works from the full-size picture, and the new size shows before anything runs. Open several pictures at once and each is upscaled in turn. A stopped upscaler is started and a missing model downloaded when you press Upscale, and while a video is being upscaled the picture waits and says so.
- **Upscaled phone photos come back upright.** A photo taken with the phone on its side came back lying down, and a cut-out came back on a solid background. Both now look as they did before, only larger: on the Upscaling page, one picture or several, in Files, in the phone app and on the Image Edit page.
- **Large photos upscale on smaller cards.** A 12 megapixel photo at 4x took about 10 GB of video memory. It now takes under 4, with the same pixels, because the result is put together in main memory a tile at a time. Face Enhancement works on such photos too, where it used to fail.
- **With other people, only the chosen faces change.** Putting your person into a group scene used to redraw everyone a little: smiles, sleeves, signs on the wall. Now everything outside the heads you chose is exactly the scene you picked from. Compare shows that scene, and Run again makes another take of the same face.
- **VarkVid and Citizen Cane have their own planner.** VarkVid and Citizen Cane's shot writer plan on gemma4:12b, or qwen3.5:4b on a smaller card, where it is installed, whatever you chat with.
- **Planning no longer hangs behind a chat model kept ready.** When the card could not hold both, a video plan on another model waited without end. Room is made first; the chat model loads again with your next message.
- **See which chat replies used a file.** A file's Properties window lists the saved chat replies that were given text from it, with what was asked, when, and how many passages. Pick one to open the chat at that reply. Useful after you correct or replace a document: these are the answers to look at again. Replies made before this update, or given a copy you have since deleted, are matched by file name.
- **Follow a picture.** On the Image page, add a picture and Z-Image Turbo makes a new one in the same pose, with the same depth or along the same outline, and your prompt decides the rest. What is followed is shown before anything renders, and a slider sets how closely. It works with your LoRAs, and with characters trained for Z-Image. The first time, press Install: 6.8 GB, listed under Manage Image Models, Image editing, and removable under Manage models in Settings. Making a picture again follows the same one.
- **Add an image model says what a link is.** A ControlNet, or a single Z-Image file, left the Family box empty with no reason given. The window now says what the link is, and where the built-in ControlNet for Z-Image is used.
- **Add a video model works from Settings again.** Since 3.12.0, adding a LoRA, a video model or a text encoder from the model list in Settings said "No shipped model in this list takes that role" and could not go on. The models it can go on are listed again, as on the Video page.
- **Cards resize from their edge line.** A card could be resized only from the 8 pixels inside its border, so a press on the line itself often did nothing, most noticeably on the left of the Jobs card. The edge now answers on both sides of the line, on every page of cards.
- **Film Crew films have their music again.** The score was refused because the film itself still held the graphics card. The card is now given back after the last clip, and if another job takes it first the score waits for it.
- **Cancel a Film Crew production.** A running production has a Cancel button, also in Activity, in chat and as `guaardvark film-crew cancel`. A clip stops at once and a picture at its next step; finished ones are kept, and Retry stage goes on from there. Deleting a running production now stops its work too.
- **Self-improvement works from the System Map.** A finding now reaches the code agent with what the map knows about it: the code at each place it names, who calls it, why it was written and which tests cover it. The agent is offered the four tools a fix needs instead of every tool Guaardvark has, which overflowed smaller models. A fix is tried in a scratch copy, where its tests have to pass, the map has to stop reporting the finding and nothing in use may disappear; one that fails goes back to the agent with the reason, up to three tries. You are only asked about fixes that held.
- **A fix that failed its checks can no longer be approved.** Pending fixes says what failed and offers Reject only. A fix is listed once its checks have ended, and a test it makes hang, a test file it stops from loading, or a function it removes while something still uses it counts as failed. A fix that would leave a file broken is refused before it reaches the list.
- **Findings are looked into once.** The System Map shows what the last run concluded on each finding, and it is left alone until its files change. Serious findings could be skipped for good when the map had been rebuilt first; they are now picked up. Work on System Map findings, a new switch on the Self-Improvement page (off), takes on one more finding after each clean self-check.
- **The System Map reports fewer false alarms.** It knows the addresses extensions serve, addresses picked from a lookup table, and the difference between a one-segment address and one that takes a whole path.
- **Download and Open work for files at the top of the output folder.** Their chat file cards answered "Invalid filename".
- **Chat works out what you want from a picture you share.** "Turn this into a video" used to be sent to the picture editor word for word. Chat now looks at the picture and your message together and decides: answer a question, read its text, edit it, cut out the subject, make a new picture, an infographic, a video or a 3D model. The tool gets a request written from what the picture shows, and the next messages are read with that picture in mind.
- **"Make a better infographic than this" makes an infographic.** Chat copies the facts out of the picture you shared, plans a page with them and draws it, with MOSS-Image when it is installed because it spelled such pages best. It says what the page sets out to do better, names any fact that did not fit, and reads the finished page back: when it finds a wrong word it draws the page once more, and it tells you what it still sees wrong. Give the headline a look yourself.
- **Long infographics keep their last lines.** When a page needed more words than the picture model reads, the last labels and the footer were lost. The description of the artwork is now shortened instead.
- **Cancel works while storyboards are drawn.** On the Music Video page the button was grayed out for as long as pictures were being made. It now reads Stop storyboards and ends the picture in progress and the ones after it. Finished pictures stay, and Generate Storyboards draws the rest.
- **Storyboards give their memory back.** With Z-Image Turbo, a music video's storyboards left the picture model in main memory after the last picture, about 30 GB of it, until the worker closed. It is unloaded as soon as they end or are stopped.
- **Change a music video after you made it.** The song, cast, photos and LoRAs of any music video can be changed from the video itself. Before anything happens you see which pictures and clips the change makes out of date; only those are made again, and the video as it was is saved under Versions. A new mix of the same song keeps every cut that lands on the same beats.
- **Training libraries install again.** On a new install, Install in Settings > Training libraries always failed, because a package Guaardvark had since updated was too new for the pinned set. The set is now Unsloth 2026.12.19, TRL 1.20.0 and Datasets 5.2.0. If something on your computer cannot work with it, the button names it before anything downloads.
- **Watch a fine-tune as it runs.** The step and loss of a text fine-tune now reach the Training page while it runs. Nearly all of those updates were being lost in the log.
- **Folders in the Home page's File Manager.** Folder and file icons are readable in the small card and can be dragged into the order you want, and a double-click opens the folder. Before, the second click could land on the Delete button that had just appeared under it.
- **Crop on the Image Edit page.** Draw the area to keep, pick a shape such as 1:1, 4:5 or 16:9, or type an exact size in pixels. The crop is cut from the photo at its full size, needs no model, and is saved beside the original. Edit this result takes it straight into the next edit.
- **Expand by percent.** Expand takes a percentage of the photo for each side, or for every side at once, as well as pixels. The new size and where the photo will sit show before anything runs. A size the editing model cannot fill is refused there with the reason, instead of coming back with its edges trimmed.
- **Expanded pictures join the photo.** The added area used to leave a visible rectangle around your photo, with legs, tables and roads stepping sideways at its edge. Lines, limbs and surfaces now carry on past it in the photo's own tone and texture, and your photo's pixels stay exactly as they were. Guaardvark makes small drafts first and finishes the one that fits. This needs Qwen-Image-Edit, the same model as before.
- **Edited pictures show when outputs live in another folder.** With `GUAARDVARK_OUTPUT_DIR` set, pictures made in chat and on the Image Edit page were saved there but looked for in the default folder.
- **Watch a video in the terminal.** `guaardvark play clip.mp4` shows a muted preview in the terminal window, in color, on Linux and macOS with FFmpeg installed. Space pauses, q quits, `--loop` repeats.
- **Video packages.** A VarkVid video can now be one file: a zip with its script, pictures, clips and music. Open a package on the VarkVid page (or drop it on the Plan card), check the shots and approve; the words are used exactly as written. Save as package turns any VarkVid video back into one, to share or to render on another computer. `guaardvark varkvid open` and `pack` do the same in a terminal, and the format is described in docs/video-packages.md.
- **The inside of a PC, in 3D.** A VarkVid video package can include a shot of a see-through computer: each part lights up as the narrator names it, and power, heat and data run between them. It is drawn without a graphics card. The video packages guide shows how to ask for it.
- **VarkVid gives you time to read.** A shot stays up long enough to read what is on it, however short its line, and Stay on this shot adds more. A clip is shown for at least six seconds, or its whole length.
- **Drop a picture or video on a shot.** The shot becomes a picture or clip shot and keeps its words. When both shapes are made, the tall one can have its own file.
- **A banner and spoken names for VarkVid.** Words such as a shop's name and address can stay across the top of the whole video, and you can spell out how a name is spoken while the captions keep it as written.
- **Hear a voice before you render.** On the VarkVid page every voice in the list has a play button, and so do the narrator, each speaker and every shot. They read lines of your own plan in the voice the video will use, so a voice can be chosen without rendering or planning again.
- **The microphone stays where it is.** Turning voice chat off dims the microphone buttons instead of removing them, and one click on them turns it back on.
- **What's new opens at once.** Right after an update, pressing See what's new could look like it did nothing for several seconds. The window now opens immediately and fills when the notes arrive.
- **Tips keep out of the way.** A tip opens only after the pointer rests on a button, closes when it leaves, and no longer catches a click meant for the button under it. The "Did you know?" tip has a row of its own on the Home page, so it never covers anything.
- **Video chat is out for now.** It looked at one still picture for each message. The camera button returns when chat can follow live video.
- **Image Gen offers only what your computer can run.** Models that need more memory or a graphics card you do not have are no longer suggested or installed first. Without a graphics card, Realistic Vision is suggested, and a whole batch renders, only slower. The Video page says when a model needs a graphics card before you press Generate.
- **Auto uses the settings of the model it picks.** A picture that names no settings starts from its own model's, instead of the ones made for Z-Image.
- **ComfyUI installs itself where you press.** With a model's files downloaded but ComfyUI not yet installed, Apply edit on the Image Edit page queued an edit that failed at once, and a ComfyUI picture batch or a Long Take's pictures did the same. Image Edit, the Video page (retry, resume and re-render included), picture batches from the form or a CSV file, Long Take, the clip bridge, Music Video, Film Crew, Cast sheets drawn by a ComfyUI model, Image-to-3D, MiniMax Music 3 songs and the Media page's Regenerate now check before anything is queued and offer Install ComfyUI right there, show its progress, and send your request again when ComfyUI is running. A job scheduled for the night shift is checked the same way when you press Schedule, not when it runs. A cut-out (Remove background) needs no ComfyUI and runs as before. On the Video page ComfyUI is named before the smoothing weights when both are missing. Film Crew also refuses a new production when no video model on the machine can render its clips, instead of failing at the last stage. Over the API the refusal is a 409 with the code `COMFYUI_NOT_INSTALLED`.
- **Project templates.** Save a Music Video, Long Take or Film Crew project as a template file with Save as template, and start a new project from one with Load template. A music video template lays its shot prompts over your own song: on the song it was saved from the cuts land where they were, and on another song each section takes the template's prompts for the same kind of section, in order, and a section the template does not have draws from the whole template. A long take arrives planned, with every picture line and clip note, and nothing is drawn or rendered until you ask. A template holds text and settings only, never media, cast, model files or anything about the computer it was saved on. A model the template names that you do not have is reported when the file is loaded, with what will be used instead, and a file that cannot be used says why before anything is made.
- **3D figures that move.** On the Studio's 3D page, press Add moves on a model of a standing person or robot: it gets a skeleton and 17 moves, from walk, jog and sprint to dance, jump, roll and taking cover against a wall. Pick one and it plays in the viewer, or download the .glb with every move in it. In five of them, such as Aim and Back to the wall, the figure holds a pistol. The first press installs the model behind it (about 1.1 GB) and then adds the moves, even if you leave the page. It works best when both arms are held away from the body, and says so when they are not.
- **Long Take and the Video Editor are one page.** The Studio menu now has a single Video Editor: build a long take clip by clip, then cut clips to a song, caption and export without leaving the page. Old links to the Long Take page open it. The Cut card's File menu opens the projects you saved in the earlier editor, and saves, renames and deletes new ones.
- **Put words on your video.** Above the Cut card's preview, drag Text onto the picture, place it, and set its words, size, color, turn and times. It is drawn in the finished video where you put it.
- **Arrange for me.** On the Cut card, the Art Director watches your clips and lays them over the song. Adjust any clip with director's notes, where energy, motion and mood now place a clip on the louder or quieter parts of the song, then Make the video, or use Quick render to do both in one press. Ctrl+Z undoes changes to a cut, and Space plays or pauses.
- **Cut clips together in the Video Editor.** Three new cards sit between the take and the player: Library, Cut and Captions. In Cut, list clips in the order you want (a take's own clips with one button, videos from the Library, or files dropped from your computer) and press Make the video. A song is optional. You get an MP4 and a Shotcut project to finish by hand.
- **A library that shows everything.** The Library card lists videos, songs and pictures a page at a time with a search box, instead of stopping at the newest hundred or two.
- **Cancel stops an audio job.** A voice clip, a song or a sound effect used to finish and land in your library after you pressed Cancel. It now stops where it is, leaves no file, and shows as cancelled. A song or sound effect whose model is still loading stops as well.
- **See how much of a character's description a picture reads.** On Z-Image, a picture of one trained character alone now reads the whole of its identity bible instead of the first 480 characters, so a small tattoo or a watch named near the end shows up. Your request always keeps its place. With two or more characters in the picture each still gives its first 480, because longer texts made them swap tattoos and jewelry. Other models read 480, and a head-to-toe picture 280. The Cast page counts as you type and says what is read.
- **Set what a character is before you train it.** A character described before any photo could train as "person" without a word about it. Training Data now shows what it will train as, a woman, a white wolf, a red sports car, and you can change it. Your photos' captions follow.
- **A finished sample shows its own prompt.** After you edited a character, the tip on a finished picture showed the new prompt instead of the one it was made with. A picture finished and edited before this update may still show the later one.
- **The right LoRAs for two characters together.** When two characters share only one model, the image LoRA picker for keyframes and Film Crew's storyboards now offer LoRAs for that model.
- **Long imports are not called timed out while they wait.** A document waiting its turn for more than 45 minutes was marked as timed out. It now has the same day the footer gives it.
- **Make a long take's clip from the Cut card.** Right-click a clip on the Cut card to make it, make another version or change its length. When the new clip is ready it takes the old one's place in the cut.
- **See what a change renders before you make it.** Changing a clip's length now names the clips that will be rendered again, with their length and seed, and the ones that are kept. A clip you go back to, or one that only needs cutting shorter, is taken from what you already have and says so. The timeline marks every clip still to be made, and Change length is in each clip's right-click menu.
- **Stop ends the picture being made.** Cancel on the Image Gen page only kept the next pictures from starting, and the one on the graphics card ran to its end. It now ends at its next step, with every model, and the pictures already finished stay. The same holds for picture edits, looping animations, a Long Take's pictures, the first pictures of a video batch, and cancelling from the job list or a connected agent.
- **Click a thumbnail, see the picture.** The whole tile in Generated Images opens it; the small eye button is gone.
- **The picture viewer goes back as well as forward.** After stepping on from a batch that was still rendering or had been stopped, there was no way back into it. The arrows now go through the same batches in both directions.
- **NumPy 2 and OpenCV 5.1.** The libraries behind pictures, video and audio move to their current versions. The first start after the update downloads about 160 MB more and takes a few minutes longer. With Network Access off, Guaardvark keeps the versions it has until downloads are allowed.
- **Save your cut as a project.** The Cut card has a File menu: save the cut under a name, open it later, save a copy, rename or delete it, and Ctrl+S saves as you go. Projects from earlier versions open with their clips, song, texts, notes and arrangement.
- **Put text on the picture.** Drag Text onto the Cut card's preview, drag it to its place, and set its words, size, color, turn and when it shows. Make the video draws it exactly there; moving it afterwards redraws only the text.
- **More on the Cut card.** Each clip has a thumbnail and shows the part the Art Director kept, and an arranged cut has its song volume back.
- **The install screen stays in place.** While the installer waited on a system package, its status board slid across the terminal and left broken lines behind. It now redraws in one place.
- **Make the video sets itself up.** The first time, Make the video installs the cutter it needs (about 35 MB) and then makes your video. It used to stop at a notice you had to scroll to.

## 3.12.3 — Approving a tool from another device needs the key

- **Security: approving a tool from another device needs the key.** With Network Access on, another device on your network could ask for a tool in chat and approve it itself, which let it read and change files, and could reach a few routes that run an agent without asking. A yes now counts only on the Guaardvark machine or from a browser signed in with its API key (Settings > Access), and those routes need the same. If you approve tools from a second computer, sign in there once. With Network Access off, the default, no other device could reach this. If yours is on, update now.
- **Songs asked for in chat can write their own lyrics.** A song asked for without lyrics came out instrumental every time. Chat now has the lyrics written when you ask for singing, and says so when lyrics are too long for the song's length.
- **Audio Studio shows songs started elsewhere.** A song, voice or sound started from chat, a schedule or another agent now shows its progress on the Audio Studio page.
- **Batches survive a restart.** A picture batch that was waiting when Guaardvark restarted stayed "queued" for good and could not be cancelled or removed. It is now marked interrupted and can be run again.
- **Pictures on AMD Radeon cards.** Some picture models failed at once on ROCm, because a faster mode was switched on that the card cannot run. It is now tried first, and left off where it does not work.
- **The agent types addresses in a browser it just opened.** It was refused three times and gave up.
- **Agents connected over MCP receive a finished picture**, not only a link to it.

## 3.12.2 — Pick MOSS-Image and Ideogram 4 to train a character, and full-body cast pictures

- **Train on MOSS-Image and Ideogram 4 from the Cast page.** Train LoRA on now also offers MOSS-Image and Ideogram 4. They arrived in 3.11 but were missing from that list, and could only be reached through the default in Settings. Both need Linux, an NVIDIA graphics card and a download of about 25 and 48 GB; a computer that cannot train on them, or whose card has too little memory, is told so before anything is downloaded.
- **Full body means full body.** Asking for a full-body, full-length or head-to-toe picture of a trained cast character gave a headshot, because the character's description, mostly face and hair, was placed ahead of your words. Now the framing and your words come first, and the description is shortened, without freckles, moles and other small detail. A Z-Image character's file is applied more gently, because a small face could melt; a strength you set yourself is used as it is. In Image Gen a 1024 x 1024 square, picked or default, becomes an 832 x 1216 portrait so the feet fit. The same wording works in chat, Film Crew, Music Video and the video pages.
- **Edit a character's description and pictures follow it.** The Cast page keeps a description and a short list of features, and both go into every picture. Changing the description left the old list in place, so a color you had corrected kept coming back. Saving your own description now replaces both, and Train and Generate keep it as you wrote it; before, they could read the photos again and overwrite it. Sync identity from photos is still there when you want the photos' version back. An empty description leaves a trained character's look to the training.
- **Changing the training base uses that base's settings.** A character trained on MOSS-Image and then on Z-Image kept two MOSS-Image settings the page does not show, and a 16 GB card dropped the Z-Image training from 1024 to 512 pixels. Resolution, rank and alpha now follow the new base too, except a number you changed yourself. Choosing a base for the next training no longer changes which model an older character's pictures are drawn on.
- **Long character trainings get to finish.** On an NVIDIA card a training was ended after 4 hours at most, and SDXL after 30 minutes; Z-Image and SDXL had nothing saved by then. A training now has about three times as long as it takes on a 16 GB card, up to 8 hours (a Mac keeps its 3 hours). One that makes no progress for 45 minutes is ended and says so, on every base.
- **The model list opens again.** Manage models failed with "'str' object has no attribute 'is_dir'" once PuLID's face encoder or MOSS-Image's training files were on the computer.
- **FLUX 3 Klein starts on computers with less memory.** A picture waited for 16 GB of free system memory plus a reserve. It now asks for 8 GB plus the reserve, about 11 GB free on a 28 GB computer.
- **The agent's models load before its first step.** Each has up to 5 minutes to load, instead of having to fit inside that step's 45 seconds.
- **The agent's screen installs in Docker.** In the container images, Install in Settings, Agents answered with a sudo command that cannot run there. It now installs directly, with Firefox ESR where Debian has no plain Firefox. Install it again after updating the image.
- **Agents can open Ubuntu's current terminal.** With desktop automation switched on (`GUAARDVARK_DESKTOP_AUTOMATION=true`), Ptyxis is on the list of apps an agent may start.
- **Manage models shows Z-Image's full size.** When Z-Image is set to render through ComfyUI, its two ComfyUI files now count in its row and go with Remove.
- **Security: outside devices can no longer start four installs.** Installing speech recognition, melt, Shotcut or the agent's browser could be started without a key by any device able to reach Guaardvark. It now needs this computer, your API key, or a device on your local network while Trust local network is on. Update if other devices can reach your Guaardvark.
- **Screen readers name more buttons.** The picture viewer's arrows, Download and Close, the icon buttons on the Upscaling page and the chat box's clear-pictures button now have names.

Thanks to patmansk and zawarudo-coder, who wrote seven of these changes.

## 3.12.1 — Updates install when files were copied over an older checkout

- **Update now works on installs with copied files.** An install whose files came from a release zip or another machine stopped with "untracked working tree files would be overwritten". Those files are now moved aside first, and put back if the new version does not start. The message after a failed update also no longer tells you to run `git stash pop` when your edits are already back.
- **If Update now has already stopped this way**, your install is unchanged, but its updater needs replacing once. Press Check for updates, run `git checkout refs/guaardvark-update/candidate -- scripts/apply_update.py` in the Guaardvark folder, then press Update now. Your own files are kept, as above.
- **An update that cannot finish leaves things as they were.** It now checks first that it may write in every folder the release changes, and going back to the earlier version no longer stops on files the restart had changed.

## 3.12.0 — Guaardvark Chat for computers without a graphics card, real PDF and Word files, and long takes built clip by clip

- **Guaardvark Chat, for computers without a graphics card.** The same Guaardvark with the studio left out: chat, memory, your documents and Plan mode, in a small install that skips PyTorch and the media libraries. Start it with `./start.sh --profile chat`. The chat model is picked for the computer it finds, and instructions are read ahead of time so a reply starts sooner. The better PDF reader can be added from Settings.
- **Real PDF and Word files.** Ask for a PDF or a Word document and that is what you get, with headings, lists, check boxes, tables and bold text. Before, a file named .pdf held plain text. A name whose format cannot be written from text, such as .xlsx or .zip, is now refused with what to ask for instead.
- **Files written in chat open.** Download and Open on the card of a PDF, Word, CSV or code file written in chat now give you the file; before, they answered that it was not found.
- **Install carries on after you turn on Network Access.** For better document search, the PDF layout models, a plugin or the training libraries, pressing Turn on Network Access now goes straight on with the install you asked for, instead of asking you to press it again.
- **Tables in your documents are read.** With the PDF layout models installed, tables in PDF, Word and PowerPoint files were left out of the knowledge base, along with any page the layout models took for a picture. Tables are now kept row by row and such pages are read from the PDF's own text. Index a document again to pick up its tables.
- **Long files get finished.** Writing a file from a description no longer stops at three minutes, and Stop ends it, also while the model is still loading. With the smaller Qwen models a long file could also dissolve into thousands of loose words; it now reads to the end, and a file the model could not finish says so.
- **Stop works sooner.** Stop now ends a reply while the model is still loading or still reading your message.
- **Faster document search.** Looking for repeated passages takes far less time: only passages that share wording are compared.
- **Chat starts Ollama again.** A message sent after Ollama was stopped outside Guaardvark now starts it; before, it waited 30 seconds and gave up.
- **Switching profiles takes full effect.** After choosing another profile in Settings and rebooting, settings of the earlier profile no longer stay behind.
- **Slow 3D models and pictures get to finish.** A 3D model, picture edit or still that needs longer than usual, on a smaller card or beside a chat, now carries on while it is still working instead of stopping at a fixed 10 or 15 minutes. One that is really stuck still ends.
- **See what an answer read.** When a reply used your files, each document is named under it. Press one to read the passages the reply was given, with their section or page and how they scored. It is there after a refresh too.
- **Videos finish on a new install.** The first start now installs melt, which puts the finished video together for the Video Editor, music videos and VarkVid, along with the effects behind the glow and pixelate filters. The Install melt button brings both as well, and Fedora's melt, which goes by another name, is found.
- **Black Tie theme.** Tuxedo black, ivory and old gold, with red kept for alerts. Choose it in Settings, or run the terminal with `--theme blacktie`.
- **Director's notes that move the cut.** In the Video Editor, a clip's energy, motion and mood notes now place it on the louder or quieter parts of the song.
- **Filters that show.** Six of the editor's filters (desaturate, vignette, pixelate, slow zoom, vertigo and pan) changed nothing in the finished video, and any filter missed a clip that was not used from its first second. All thirteen now show.
- **Plan and Render start the Video Editor.** Pressing Plan or Render while the editor's service is stopped now starts it and carries on. On a new install, where the service's packages are not there yet, the page offers Turn on Network Access; the next press installs them and makes the plan. Before, the press answered "Video Editor service not running".
- **The Art Director says what it watched.** Plan now watches your clips with whichever installed chat model can read pictures. A clip it could not watch is named with the reason and placed without a reading; before, every clip came back with the same neutral reading when one fixed model was missing.
- **Switches that get what they need.** Turning on 2× upscale or Fix anatomy on the Video page installs the small model it needs and then carries on, instead of failing the clip. Every video model's Install now brings the upscaler.
- **More presses that get what they need.** A chat message sent without the chat model installed, or with a picture when no installed model reads pictures, offers Install and then sends the same message again. In Voice settings, pressing a voice that is not on the computer downloads it and selects it. VarkVid's Approve and render installs melt or a voice first, Music Video has an Install melt button, switching on Face Enhancement in Upscaling installs what it needs, Swarm's launch buttons start the plugin, and a Film Crew render starts Audio Foundry for its score and voices. On the Video page, a speed profile whose LoRA is not installed is marked "not installed" with an Install, and clips render at standard steps until it arrives.
- **Every job in the footer.** The plus sign in the footer now lists all work under way, renders included, each with an X to stop it. Stopping a chat picture, a picture edit or a 3D model now stops the work on the graphics card as well; before, only the progress line closed.
- **Tracks in Audio Studio.** A Tracks card lists the songs, sounds and voice lines you made before, newest first. Pick one to play it in the Studio Monitor with what it was made with, or press Adjust to fill the form from it.
- **Name a song, get its sound.** With ACE-Step 1.5 and Polish on, a style such as a film theme's title, an artist or "music for a birthday party" is turned into a description of the sound it calls for, shown in the Polish card to edit before the song is made.
- **Opportunities in Outreach.** A new view ranks the conversations a search finds by relevance, freshness and whether they ask a question. Save one, dismiss it, mute its community or draft a reply; nothing is drafted or posted until you pick it. An approved draft that is edited goes back for review.
- **An X for every delete.** Delete and remove controls are a plain X in the normal button color on every page; the garbage can icons are gone.
- **Swarm: cherry-pick, and failed branches cleared.** A swarm can now put each task's own commits on the base branch in dependency order instead of merging, and can remove the branch of a task that failed or changed nothing after saving what the agent left as a patch. Both are in the launch dialog.
- **Discord /imagine waits its turn.** A picture asked for while another job holds the graphics card now waits in line, and the person is told once, instead of timing out after two minutes.
- **Every model in one list.** Settings › Generation › Manage models shows every model Guaardvark can install, from image and video to voices, chat and Cast training: what is on this computer, how much space it takes, and what you could add, with the total and your free disk space on top. Search, filter by kind and sort by size. Install works as before.
- **Remove any model.** Each installed model has an X in that list, including the ones that ship with the app. Before anything is deleted you see the files and the space you get back. A file another installed model still uses stays, and nothing is removed while a render or a download is running.
- **Long takes, one clip at a time.** Right-click a picture, its bar on the timeline or the clip in the player and choose Make this clip to render that clip alone. After each clip, the clips ready from the start are joined so you can watch the take as far as it goes, and each new clip is read against its neighbors: a join that jumps or changes pace is marked on its picture, with the reading in the picture's dialog. The wand is told how the clip before ends when it writes the next note. From chat and the command line, ask for one clip by number.
- **Set a clip's length without a song.** Every clip-by-clip take now shows the timeline. Drag the end of a clip, or type a length in its dialog, and the clip is made again at that length from the seed it has; the clips after it start sooner or later. The clip it replaces stays as an earlier version, and a version already made at that length from the same seed is taken up again with no render. A clip that runs free is shortened by cutting it, with no render.
- **Zoom the long take timeline.** Hold Ctrl and turn the mouse wheel over the timeline, or pinch on a trackpad, to stretch it around the pointer; the ruler goes down to quarter seconds, so a clip's end can be set exactly. A button on the ruler shows the whole take again.
- **Scrub the long take timeline.** A red playhead shows where the player is. Click or drag on the ruler to move through the take: the player shows that moment, from the joined video when it is current and from the clip under the playhead when it is not, and play carries on into the next clip so a join can be watched before the take is joined. Drag the grip under the clips to make them taller.
- **Long takes keep your character.** Start a long take from one picture, or choose a Cast member, and every new picture is now made out of the first one instead of drawn from words alone, so the same person walks through the whole take (this needs MOSS-Image Edit from Models; without it pictures are still drawn from words, and Take settings says so). Each clip that does not sing is told who is in it, in words written from your first picture that you can edit under Take settings. The face in every picture and clip is compared with the first picture (this needs the InsightFace pack from Manage Video Models): a picture made from an earlier one, or a clip, that changed is made again once, a picture with your character's Z-Image LoRA when there is one, and what still differs is marked. To draw each picture on its own as before, choose Draw each under Take settings. Takes you already made keep their clips.
- **Long takes that keep going.** For a walk or anything else that goes on in one place, choose Keep going under Add picture: the next clip starts on the last frame of the one before, with its light, color and sharpness kept close to where the take began.
- **Smooth long takes from the start.** A joined take is now smoothed to twice its frame rate unless you turn that off, so movement no longer looks choppy. If this machine cannot smooth it, you still get the video, with the reason shown.
- **Lip sync at the quality you pick.** On the Video page, lip sync now has its own quality: Quick, Full for more movement and a wider mouth, or Cinema, which draws the full take again at 1280×720. Before, it always rendered the quick way, whatever the page said.
- **Better versions of a lip-sync clip you like.** A quick lip-sync clip has a Render in full button: the same picture, voice and seed at 25 steps. Make it 1280×720 draws a finished take again at the larger size and keeps its performance.
- **Clip times from your own machine.** After the first clip, the time shown for the clips still to make comes from how long they took here.
- **Keep ready and renders.** With Keep ready on, the chat model no longer loads onto the card just as a render in the worker claims it, which could end the render with out of memory.
- **Drop files onto a long take.** Drag pictures, a song or a video from your computer onto the Long Take page. Pictures land at the card you drop them on, or at the end of the row; a song goes under the take; a video comes in as a clip where you dropped it.
- **Long takes that sing.** Put a song under a clip-by-clip take and choose which clips sing. A timeline shows the clips over the song's waveform: drag a clip to move it, drag a singing clip's edge to change how much of the song it sings. Add a video brings in footage you already have as a clip that is never rendered.
- **More kinds of files in your knowledge base.** EPUB books are read in order, with their title and author, along with Jupyter notebooks; before, both ended with nothing indexed. You can now add these, PowerPoint slides, mailboxes (.mbox) and HWP documents from every upload button, the chat's paperclip and folder import, and the chat can open them. A document that cannot be read says why, such as a password, copy protection or an old PowerPoint format.
- **Safer PDF reading.** The PDF reader (pypdf) is updated to 7.4.2, which stops a specially made PDF from using up the machine's memory.
- **Preset arguments for connected MCP servers work.** When a server's configuration fills in an argument the tool requires, the chat model is no longer asked for it and its call is no longer refused as incomplete.
- **Use your own PostgreSQL address.** `DATABASE_URL` can now leave out the password or the port, name a socket folder, carry options such as `sslmode`, and hold a password with special characters written percent-encoded. Before, documents could not be indexed with such an address, `start.sh` refused it or tried to reset the database user, and backups failed on an encoded password.
- **Code releases that start.** A code release zip now carries every file a running install needs, and its release notes; before, one unpacked on a fresh machine did not start.
- **The phone app from the pairing page.** Remote Access's pairing page links to the Android app on Google Play and shows a code the phone's camera opens.
- **3D models in the Android app.** Studio has a 3D page of its own: take or pick a picture, make a textured 3D model on your computer, and turn it with a finger when it is done. Pinch to go close, look at the front, side or back, let it turn by itself, or see the bare shape in clay. Save or share the .glb. Leaving the page or closing the app keeps the run. Image Edit is in the Studio menu too. (Arrives with the next app version.)
- **Stand a 3D model in the room.** In the Android app, open a 3D model and press Stand it in the room: it appears on your floor or table through the camera, with a shadow and the light of the room. Drag to move it, pinch to resize, twist to turn, or choose Small or Big; its height is shown. It needs a phone that supports Google Play Services for AR, which the app explains before it starts. (Arrives with the next app version.)

## 3.11.0 — Long takes you can direct, LoRAs on every render, search everywhere, and the Android app

- **Before you update:**
  - The Approvals page is gone. Each approval now sits on the page it belongs to, and social accounts and their posts moved into the Outreach page.
  - WordPress Sites and WordPress Pages are tabs on the Websites page, and Video Text is a card on the Video Editor.
  - On most pages the main action (Generate, Render, New and the like) moved to the page header, in the same place on every page.
  - Copying your browser sign-ins into the agent's browser is now a switch in Settings, off until you turn it on, and it copies sign-ins only.
  - The Long Take join settings that rendered worse were removed; a bridge can even out brightness and color across the join instead.
  - A new long take is made one clip per picture, five seconds each, instead of in one pass. The one-pass method is still there, and takes you already made open as before.
  - Waiting GPU jobs are now ordered by kind of work (Balanced) instead of strictly first come, first served. Settings has a three-step slider to change it.
  - On an NVIDIA card with driver 580 or newer, the first start after the update downloads about 0.7 GB so speech-to-text can run on the GPU.
  - The Cast angle check uses its own vision model, picked from what you have installed, and is skipped when none fits.
- **Long takes you can direct.** Tracking moves, a follow move, quick camera turns and a Follow builder join the push-ins and pans. A take can be 16:9, 9:16 or 1:1 at quick, draft or full size, choose its keyframe model and Cast members, and time each camera move. Undo steps back through your edits, earlier renders are kept as versions you can return to, and a review pass looks over the result. Start one from chat, the CLI or MCP.
- **Long takes, clip by clip.** Put pictures in a row, write a note between them, and each stretch renders as its own clip. Change one picture and only the clips beside it are made again. A wand writes the note between two pictures from what they show, renders queue while you keep editing, and a finished take opens as a Video Editor project.
- **Bridge clips.** Give Guaardvark the end of one video and the start of another and it renders the footage between them and joins all three. Describe the bridge in a plain sentence.
- **Your LoRAs on every render.** Image, edit, video, keyframe and storyboard renders take the LoRAs you pick, each at its own strength, on the Music Video, Film Crew, Long Take and Video pages and from chat, the CLI and MCP. One cut or shot can carry its own. On Image Gen, LoRAs also stack with a Cast character. Image Edit now sees LoRAs added while it is open, and Qwen LoRAs from Hugging Face are filed under the model they load on.
- **Lip sync.** The Video page lip-syncs a clip to a voice track, Film Crew lip-syncs talking shots, and singing cuts in a music video are scored so a weak one can be rendered again. Paste the lyrics to check against.
- **Search.** Ctrl+K searches pages, settings, files and memories from anywhere. Folder windows search inside themselves and the folders below them.
- **Cast.** A face can be built from a member's own photos, a member gets a cover image, the sheet can be drawn with a different model from the LoRA's base, and LoRA strength is set per render. MOSS-Image and Ideogram 4 are train bases, and ai-toolkit installs from the Cast page.
- **Voice chat.** Speech-to-text runs on current NVIDIA drivers' GPU build: a 7-second clip took 24 seconds before and half a second after. Silence and stray noise are no longer sent as messages.
- **Music and voice.** Cover a recording from your library with ACE-Step 1.5, download songs as WAV or MP3, mark up a voice script for pace and emphasis, add the optional Chatterbox Turbo, and set a default saved voice per language. Stable Audio 3 runs in ComfyUI as a sound-effects engine.
- **Models.** LTX-2.5 GGUF for machines short on system RAM, Ideogram 4, a lookup on Ollama before Install is offered for a chat model, and a Check for updates button on Chat Models. Both Ollama lookups happen only when you press the button.
- **Chat.** Replies start sooner in long conversations, which now keep a running summary, and a meter shows how much of the model's window a chat uses. Questions about your own clients, projects and files are answered from the records. Context cards and a lookup over earlier chats and outputs are available, off by default.
- **Jobs.** One card shows every job with the exact request behind it, and a finished batch can run again with edits. Long renders and trainings run in a worker of their own, so scheduled jobs, indexing and health checks keep going meanwhile, and a job started from chat or an agent waits up to an hour for a busy GPU instead of failing after ten minutes.
- **Cards.** Save card layouts and switch them with Alt+Shift+1-9, stack cards behind tabs, and keep minimized cards where you put them. The 3D page and Film Crew are on the card board.
- **For coding agents.** 31 agent skills, up from 17, and a check in CI that every route and tool they name exists. Three switches in Settings → Agents, all off by default, let a connected agent talk to Guaardvark's own chat, start self-improvement fixes, or run tasks on the agent screen. Generated files come back as absolute links.
- **Remote Access and Android.** Remote Access is a plugin with its own switch in Settings, off by default, and the Guaardvark Android app's source is in the repository under `mobile/`.
- **Security.** An HTML or SVG file stored in Guaardvark no longer runs its scripts when it is opened in a browser tab. Update if other people can add files to your install.
- **Installing.** start.sh supports Fedora and other dnf systems, installs ComfyUI over a folder that already holds models, and names the system tools it could not find. A catalogued extension installs in one step from the Plugins page or the CLI. An opt-in install counter is in Settings, off unless you turn it on.
- **Also:** CSV tables of any length are written a few rows at a time; Results lists scroll on their own; VarkVid has named styles; the kill switch stops chat replies and unloads the models; the agent browser and website crawls are held to Network Access for local addresses; AMD cards get ROCm fixes for ACE-Step 1.5, Stable Audio 3 and LoRA training; the source ZIP from GitHub is about 25 MB instead of 92.

## 3.10.0 — Videos you review before they render, long takes, and Video to GIF

- **Before you update:**
  - Guaardvark now runs in your machine's own time zone. Until now every install ran on US Eastern time, so outside that zone saved chats and jobs showed the wrong hours, and a phone could show some times hours off. Times recorded before the update outside US Eastern may look shifted. Docker installs take the host's zone through `start-docker.sh`; a `TZ` you set yourself still wins.
  - The prompt boxes no longer rewrite your prompt on their own or add fixed style words. A wand beside each box (images, video, music) rewrites it when you ask, in the direction you pick.
  - Video smoothing (2x frame interpolation, on in the Standard and Cinema tiers) needs the RIFE weights, which now come with a video model's Install, checksum-checked. If yours are missing, Manage Video Models offers them (21 MB); Draft renders without them. ComfyUI's start no longer downloads CodeFormer by itself: install it from Manage Video Models to use Fix Anatomy.
  - New music videos render with the Lightning profiles by default; the standard profiles stay available.
  - Outreach: approved drafts now post from a queue on their own, within the same posting limits, while outreach is on. Every draft still needs your approval, and outreach stays off until you turn it on.
- **VarkVid runs you review first.** A VarkVid video is now a run with a plan and a contact sheet of its shots. Look it over in chat, on the VarkVid page, with `guaardvark varkvid` or from an agent over MCP, then render it, or revise it in plain words ("make it 40 seconds", "warmer light") before anything renders.
- **Long takes.** The new Long Take page chains first and last frames into one continuous camera move of 30 seconds and more, rendered in one pass with keyframes you can place, reorder, insert and delete anywhere in the clip.
- **Video to GIF.** Turn any clip into a GIF from its own page, from chat, over MCP or with `guaardvark gif`. Length, size, frame rate and aspect start from the source video.
- **A music video from a photo.** Give a music video a photo and the person in it stars in the cuts; singing cuts can be one continuous take.
- **Image Edit grows up.** Runs queue and stay on the page to cancel, retry or adjust. Paint an area to keep the edit inside it, stack LoRAs, and try takes, seeds and a backdrop.
- **Sing it in my voice (experimental).** Turn it on in Settings → Voice and the Audio Studio's Music tab can re-sing a song's vocal in one of your saved voices. It needs the Hybrid Demucs model, installed from Manage models.
- **Syncing your other machines.** Settings and `guaardvark family inventory` show what an Interconnector sync sends and leaves out, and warn when the other machine would miss files it needs to start. Synced scripts keep their executable bit.
- **Fewer background connections.** The agent's Firefox no longer contacts Mozilla or Google on its own, and image face restoration (GFPGAN) gets an Install in Manage Video Models instead of files placed by hand.
- **Also:** voice replies start speaking at the end of the first sentence; MCP clients can stop a queued or running job with `cancel_generation`, and setup covers Codex, Grok, Antigravity, opencode and Gemini; Grok Build installs the current plugin; Delete history keeps the folders and files you made yourself in ComfyUI's output and input folders; a machine without a GPU starts as CPU-only instead of "degraded" and its GPU pages say so up front; start.sh works behind HTTPS-inspecting proxies and says why an npm install failed; Swarm tasks that name Cline stay on the provider their model setting names; outreach picks what to share from a materials bin and built-in agents come with ready-made tests; the image models dialog shows ComfyUI model downloads; Audio Studio can remove installed models; and the lyrics in media details have a copy button.

## 3.9.0 — Pictures into 3D models, a singer on camera, and video chat

- **Before you update:**
  - The install command now installs the newest signed release tag instead of the tip of `main`, and checks the
    tag's signature before it runs anything. Running it again over a 3.8.0 install moves that install to 3.9.0 the
    same way. From 3.9.0 on, Settings → Updates does it from inside the app.
  - If you installed Chatterbox Multilingual, press Install on it again in Manage models: it moves to the v3
    weights. Hebrew and Russian now each have a language pack, installed from the same row.
  - Ollama starts with `OLLAMA_NO_CLOUD=1`, which turns off its `:cloud` models and its own web search. Set it to 0
    in `.env` if you use them.
  - A new install starts with Network Access off and asks before its first download; an updated install keeps
    reaching the internet as before. start.sh installs Node 26 LTS when it finds no suitable Node.
- **Image to 3D.** Install TRELLIS.2 from Manage Image Models, give the Studio's new 3D tab a picture, and get back
  a textured GLB model in a viewer you can turn by hand or on a turntable. Chat takes `/3d`, coding agents get
  `generate_3d_model` over MCP, and approved Cast samples gain Make 3D model.
- **Singer on camera.** A music video can cut to your singer performing the song. Guaardvark pulls the lead vocal
  out of the track and Wan 2.2 S2V lip-syncs a still of the singer to each line. One Install brings both models;
  the switch is on the Music Video page and each cut in the plan shows whether it sings.
- **Video chat.** The camera button beside the mic opens your webcam with a self-view. Every spoken or typed turn
  hands the model one frame, so you can hold something up and ask about it, and Stop tells the server to forget
  the frames.
- **Drop a file back in to make it again.** Pictures and clips now carry their prompt, model, seed, size and LoRAs
  inside the file. Drop one onto Image Gen or Video Gen and the form fills itself in. Settings → Generation turns
  this off.
- **Exports for Shorts, TikTok and Reels.** Vertical export turns any finished video into a 9:16 or square copy,
  with a blurred fill or a centre crop and a caption to paste. It sits beside Download in Video Gen, the Video
  Editor, Media, Music Video and Film Crew.
- **Updates and problem reports from the app.** Settings → Updates and `guaardvark update` look for a newer release
  only when asked, verify its signature, dump the database, install it and switch back if it does not start.
  What's new opens once after an update. Report a problem saves a zip for a GitHub issue with keys, passwords,
  email addresses and your account and machine names taken out; nothing is sent.
- **Your folders, read where they are.** Add a folder in Settings → Knowledge and chat finds, searches and reads
  the files in it without importing them. Scanned PDF pages are read by OCR on the CPU, and PDFs parse 3.7 times
  faster on the GPU when it has room.
- **The GPU shared better during renders.** The reranker, speech recogniser and PDF parser stay off a card a job is
  using and let it go when idle, a job books its memory once, and Z-Image stills are booked at what they measured,
  so the chat model is pushed off the card less often.
- **Also:** Network Access in Settings decides in one place what this install reaches (nothing, the local network
  or the internet), and offers a one-click way through when something asks; with web search on, chat searches in
  the same turn; the Music tab has song recipes, section tags and Write lyrics; Film Crew can start from a Trailer
  script; files an agent writes over, moves or deletes keep an undo copy; and a Commercial-safe models switch, off
  by default, with a generated Model licenses page, serves businesses that need one.

## 3.8.0 — VarkVid: narrated videos with no GPU, and chat that keeps answering during a render

- **Before you update:**
  - start.sh now serves the interface as React's production build, built from `frontend/` on the first start
    after the update with about 3 GB of memory. To work on the interface with live reload, start with
    `./start.sh --dev-server` or set `GUAARDVARK_FRONTEND_SERVE=dev` in `.env`.
  - That first start also moves Guaardvark's Redis settings out of the packaged `/etc/redis/redis.conf` into
    `/etc/redis/guaardvark.conf`, so Redis package updates install without a prompt. It needs sudo once: run it in
    a terminal.
  - Rootless Podman: copy the updated `docker/quadlet/guaardvark-backend.container` into
    `~/.config/containers/systemd/` and run `systemctl --user daemon-reload`. Its two new volumes keep app settings
    and the node id across restarts.
  - Playwright moves to 1.65. If you installed its Chromium for the agent's web browser, install it again:
    `backend/venv/bin/python -m playwright install chromium`.
  - Scripts that call the CLI: errors now exit 3 (server unreachable), 4 (not found), 5 (not authorized), 6 (job
    failed or cancelled) or 7 (timed out) instead of 1, and `guaardvark start --backend-only` is refused.
  - The Interconnector sends a folder under `extensions/` only when `GUAARDVARK_SYNC_EXTENSIONS` names it.
  - New installs on Ubuntu 22.04 and 26.04, WSL included, get Python 3.12 through uv instead of the deadsnakes PPA,
    so no third-party apt source is added. Existing installs keep their Python.
- **VarkVid.** A new Studio page beside Infographic turns a couple of sentences into a narrated video with motion
  graphics and captions lit word by word as they are spoken, with your own music tracks lowered under the voice.
  You approve the plan, with a still of each shot, before it renders, and Redo with a note changes the plan you
  edited rather than starting over. No graphics card is needed: a local model writes the plan, Kokoro or Piper
  speaks it, and melt (it comes with Shotcut, or as the `melt` package) renders an MP4, an SRT and a Shotcut
  project you can keep editing, all on the CPU when the card is busy or missing. The page fits one screen as
  four cards: the plan reads as a storyboard of stills, each row opens into its editor, and a finished video's
  plan opens again to change and re-render.
- **Manage Chat Models.** Settings → Models and the Ollama card open a model manager like the video and image ones:
  curated picks with download size, the memory each needs against this machine, context and license, plus a field
  for any Ollama name or ollama.com / huggingface.co link. Downloads keep going when the dialog closes.
- **Krea 2 LoRAs.** A LoRA added from a Hugging Face link can be stacked on Krea 2 Turbo and Raw renders. Kohya and
  bare Diffusers files are converted on load, files that cannot load are named before the download, Regenerate
  reuses the LoRAs an image was rendered with, and the Studio shows each file's trigger words.
- **Chatterbox in 23 languages.** Chatterbox Multilingual is an optional install in Manage models, and the Voice tab
  gets a language picker. English keeps using the English model as before.
- **Saved voices.** Record your own voice in the Audio Studio, or import a clip with its consent record, name it,
  and use it for spoken replies, the Narrate button, VarkVid, Film Crew cast lines, MiniMax H3 video and
  `generate_speech`. Settings sets the system voice for callers that name none. A saved voice that cannot be
  spoken (plugin stopped, clip deleted, consent withdrawn) is refused with the reason, never swapped for another.
- **Card pages fit the screen.** Every card page opens sized to the window. Image Gen, Video Gen and Infographic are
  condensed to three cards (Prompt, Settings, Results), with the queue at the top of Results and rarely used settings under
  More options.
- **Self-improvement fixes checked against today's code.** Each waiting fix shows whether it still fits;
  Apply all takes only the ones that do, and Reject all, Reject out of date and Clear all tidy the list. A chat plan
  stops at an action you did not approve, and the System Map ranks real defects above usage notes.
- **Chat keeps answering during a render.** While a video, image or training job holds the GPU, chat and document
  questions go to a small model on the CPU (gemma4:e4b first, when installed) and the status line says so, so the
  render keeps the memory it counted on. That holds for a render that starts partway through a reply, for
  `guaardvark ask` and other clients of the chat API, and for VarkVid's planner. Settings → Models picks that model or keeps your own chat model. A
  picture asked for in chat waits behind the render, and Film Crew stages wait for the card and show why.
- **Video on smaller cards.** Wan 2.2 5B renders from 6 GB of VRAM and the Wan 2.2 14B image-to-video pair from
  8 GB, with the weights that do not fit kept in system memory. Video model cards lead with the VRAM a model
  needs and ask before installing one the card is under. Image models show the RAM and VRAM they need, and Auto
  passes over one this machine cannot hold. Wan 2.2 14B now renders the full length asked for at 1280x720 and
  above, and idle backend processes no longer hold VRAM.
- **Stable Audio 3 Medium.** Install it from Manage models for sound effects and instrumentals up to 330 seconds;
  the FX tab gets a model picker. Music and sound-effect files record an estimated musical key, Audio Foundry
  hands its VRAM back after an unload, and a film's score uses the music model you have installed.
- **Pages keep your settings.** Video Gen, Image Gen, Image Edit, Upscaling, Infographic, Audio Studio and Music
  Video reopen with the model and settings you left, each with a Reset. Image, video, voice and audio model
  downloads keep going when their dialog closes and show in the progress footer. A power button in the header
  offers Shut down, Restart and Fast restart, naming any GPU job it would stop. New browsers start on the
  Workspaces menu.
- **Upscaling and edits.** The 4K and 8K choices set the output size, 4x Foolhardy Remacri is the default model,
  HAT-L runs at a precision that returns a picture, and an output that is not a picture fails the job. Upscaling
  on AMD cards returns clean pictures (thanks @patmansk, #452). Image edits and Expand come back at the size
  asked for.
- **Swarms on Guaardvark's own agent.** A swarm task that names no agent runs on the built-in code agent with a
  local model, so a machine with no agent CLI can launch one. The Swarm page can launch on another repository,
  the tests a task adds run before it merges, and Clean up keeps branches that were never merged. Code edits land
  only where the quoted text matches, and code tools report a failed model call instead of placeholder code.
- **A CLI for scripts.** Help is grouped into sections, `images generate` takes `--wait`, `--save` and render
  options, `images download` fetches a batch, and `doctor`, `jobs watch`, `start`, `stop` and the `mcp` commands
  take `--json`. `pip install guaardvark` installs on Python 3.13 and 3.14.
- **Outreach from chat.** `/outreach` finds posts, drafts replies and takes you through them one at a time,
  answered in words. Drafts can carry an infographic a vision model has read back and follow a voice sheet you
  keep per platform. They never answer the outreach account itself, and link only to your own pages and the
  thread they answer.
- **Safer by default.** Stored files are served and deleted only inside the uploads and output folders, and
  consent records and chat exports are never served. Two installs on one machine no longer stop each other's
  services. The Redis password stays out of the process list, and NLTK data sits in a folder only this account
  can write.
- **Also:** the sidebar reads Main, Studio, Work, Code, Agents and System, with extension pages placed inside it;
  Dashboard cards move and resize on a narrow board, and Tile cards fits them together; Expressive narration
  speaks in the voice you picked; the interface loads as a production bundle the browser caches; diagnostics and the test suite run in
  the background with live progress; Ollama runs on Intel integrated graphics, with a Vulkan driver, when they are
  the only GPU; a Linux desktop window that starts and stops Guaardvark runs from `desktop/` in the checkout; and
  first-run fixes on Windows through WSL2 follow @Dustin117's reports (#445-#451). Chat says plainly when an approval
  was declined, timed out or stopped and shows an agent's step budget; `process_file` keeps PDF page numbers;
  `guaardvark chat` no longer hangs on an open, silent stdin; and browsers no longer offer to save an API key as a
  password. Activity shows how long jobs really took, SDXL LoRAs render on Auto, a LoRA you pick is no longer
  replaced by a Cast member the prompt names, a missing LoRA file is named instead of left out, and the Fixes
  dialog's Reject all and Clear counts match what they do.

## 3.7.0 — The night shift: queue work for tonight, pause a batch, edit what's waiting

- **The night shift.** Any page with a render button can also schedule it: **Add to night shift** runs the job when
  the machine has been left alone overnight, one at a time in the order you drag on the Jobs page, and **At a time**
  runs it when you say. Video and image batches, upscales, songs, music videos, Cast and model training, Film Crew,
  infographics and swarms can all be scheduled. In chat, `/schedule` takes the same requests ("/schedule tonight: a
  5 second clip of ..."), and MCP clients get `schedule_job` and `scheduled_jobs`.
- **Pause instead of cancel.** A running video batch pauses after the clip in progress and resumes later from where it
  stopped.
- **The Jobs page says what each job is.** Cards and scheduled rows show a picture of the job, its prompt, kind and
  settings, and a waiting video or image job opens in a compact editor to change its prompt, size, length or time.
- **New models.** PAN 2 in the Video Generator and MiniMax H3 stills in Image Gen, on ComfyUI 0.46.0. Cast LoRA
  training has a stronger recipe, an Install button for the Turbo training adapter, step progress, and captions that
  leave out a character's permanent features.
- **Plugins and extensions.** `stop.sh` stops extension services too, and an extension's manifest can name the pages
  that need its service, so a new extension needs no change to Guaardvark itself. Audio jobs wait for the GPU, and
  infographics join the queue. [Mr. McBeak](https://github.com/guaardvark/mr-mcbeak), a hands-free voice front end
  for Claude Code, Codex, Grok, Antigravity, Cursor and Guaardvark, plugs in this way.
- **Safer by default.** Starting and stopping plugins and driving the agent take this machine or a key holder only;
  backup restores keep symlinks inside the checkout; a document's raw file is served only from uploads or outputs. The
  web UI runs on Material UI 9.

## 3.6.0 — Card workspaces on every page, AMD Radeon cards, your own ComfyUI, every Kokoro voice

- **Every studio page is a card workspace.** Video Gen, Image Gen, Image Edit, Music Video, Film Crew, Cast Library,
  Agents, Jobs, Plugins and the rest are boards of cards you arrange, hide and restore, with ready-made layouts
  behind a Layout button in each page header. The dashboard shows recent media and pending approvals, its header
  opens the Sticky Notes board in one click, and the top bar has a full screen button. The frontend now runs on
  React 19.
- **AMD Radeon cards.** The GPU coordinator, metrics and video preflight read AMD cards through rocm-smi, so Radeon
  cards render video the way NVIDIA cards do.
- **Run ComfyUI yourself.** A switch on the ComfyUI card points Guaardvark at a ComfyUI you already run, as the
  Ollama card already does, and the Docker guide covers ComfyUI and Ollama in their own containers.
- **Voices and upscaling.** Every Kokoro voice and language is offered, and narration runs on machines with no
  GPU. Images and videos in the library have an Upscale action.
- **Video.** Music videos and multi-clip edits fill every cut exactly, with no blank frame between clips; Wan keeps
  its native size under Low VRAM; music videos estimate their render time for the chosen model on this machine.
- **Search and chat.** Web search reads Bing's results page directly, Settings offers a re-index for better search,
  and the chat model keeps the context window it was loaded with on the GPU. The MCP server has named toolsets
  and `guaardvark mcp list-tools --json`.
- **Safer by default.** The inbound guard's review dialog shows dates, selection and Approve all; credential-file
  reads through command options are closed; API key changes, swarm launches and output registrations take this
  machine or a key holder only; aiohttp, urllib3, Werkzeug, mcp and Pillow are past their published advisories.

## 3.5.2 — PyTorch 2.14.1 on NVIDIA cards, in native installs and the Docker image

- **PyTorch 2.14.1.** The backend now picks its PyTorch build from your card and your driver, and on a current
  driver every NVIDIA card from the GTX 10 series up lands on 2.14.1: RTX 30 and 40 cards move up from 2.6.0, GTX 10,
  GTX 16 and RTX 20 cards from 2.7.1, RTX 50 cards from 2.11.0. On a 16 GB RTX 40 series card, Z-Image LoRA
  training, upscaling and Z-Image pictures came out the same as on 2.6.0, with the same memory. RTX 30 and 40 cards now meet the PyTorch 2.7 floor
  FLUX 3 Image Klein needs in the ComfyUI that shares the backend's environment.
- **The Docker image carries it too.** `guaardvark/guaardvark` is built on PyTorch 2.14.1 for CUDA 13.2.
  `./start-docker.sh --gpu --pull` uses it on GTX 16 and RTX 20 series cards and newer with an NVIDIA driver 580 or
  later, and builds a matching image on the machine for any other card or driver.
- **Audio files through TorchCodec.** torchaudio 2.11 reads and writes WAV, FLAC and MP3 through TorchCodec, and
  `start.sh` installs FFmpeg's shared libraries when they are missing.
- **Before you update:** the next `./start.sh` downloads the new PyTorch once, about 3 GB. A driver older than 525
  gets 2.7.1, and an RTX 50 card on a driver older than 580 stays on 2.11.0. CPU and Apple Silicon installs use
  2.14.1 as well, the newest release the training libraries accept.

## 3.5.1 — Windows 11 through WSL2 and Docker Desktop, and images on Docker Hub

- **Windows 11 through WSL2.** The one-line installer runs inside WSL2 Ubuntu, and the studio opens in your Windows
  browser at `http://localhost:5173`. Chat on Gemma 4, Z-Image Turbo pictures, the ComfyUI plugin and Wan 2.2 5B
  video ran on an RTX 5060 Ti 16 GB under Windows 11 Home, with no NVIDIA driver inside Ubuntu.
  `./start.sh --wsl-keep-alive` keeps Guaardvark running after the Ubuntu window closes. The steps are in
  [INSTALL.md](INSTALL.md#install-windows-11-through-wsl2).
- **Docker Desktop on Windows.** The same five containers run on Docker Desktop's WSL 2 backend and reach an NVIDIA
  card with no Container Toolkit step; chat, pictures and video ran there on the same machine.
- **Images on Docker Hub.** `guaardvark/guaardvark` and `guaardvark/guaardvark-web` are built from each tagged
  release. `./start-docker.sh --gpu --pull` downloads them and starts the stack without building anything; the
  backend image carries PyTorch for GTX 16 and RTX 20 series cards onward, and the launcher still builds for older
  cards.
- **Under Docker the chat model follows your card.** A new install picks its chat model from a live hardware check,
  so chat answers as soon as the two first models are pulled, and a model that is not installed yet is named with
  the `docker compose` command that pulls it.

## 3.5.0 — Image Edit, one desktop for Files and Media, Docker runs the Studio plugins, installs without NVIDIA

- **Before you update:** Redis 6.0 or newer is now required (redis-py 8.1 and kombu 5.7); the Docker image's Redis 7,
  Ubuntu 22.04 and later, and Homebrew all qualify. The video style measure moved to `/api/video-style/*` and
  `guaardvark style`, and its old routes and command are gone.
- **ONNX Runtime's usage telemetry is off, and the trainer check stays offline.** ONNX Runtime, a dependency, sends
  usage events to Microsoft unless told not to: a device id, the interpreter's path, the CPU and OS, and the file
  names of the models it loads. Every Guaardvark process now sets the switch that turns this off. Installs from
  3.0.0 on carried it, and it was not declared in `egress.json`. Update and restart to pick up the switch. On a
  machine without a usable GPU, the check that ends a Training libraries install no longer imports Unsloth, whose
  error hint fetched download.pytorch.org.
- **The Image Edit page.** New scene, same face keeps a person's face from up to three photos and puts them
  in a scene you describe, with a face check and a consent step per photo and a measured likeness score on
  the result. It can also put the face on one person in a group scene, or restage the original photo with
  FLUX.1 Kontext. Edit, Expand and Remove background share the page, and photo edits take a seed.
- **New image models.** MOSS-Image renders in the Studio, in chat and for infographics, with LoRA stacking
  and an Edit LoRA. FLUX 3 Image Klein is in the Studio; it renders on a ComfyUI running PyTorch 2.7 or newer, which
  RTX 30 and 40 cards get by running ComfyUI from its own environment, and its refusal says how to get there. FLUX.1
  models (dev and schnell) can take a replacement T5-XXL or CLIP-L text encoder, picked per render.
- **Files and Media share one desktop,** with Icons, Thumbnails and List views, and it lists everything below
  a folder by kind. Songs and sounds appear in Media, and a details view shows each file's recipe. Media
  regenerates images, clips, songs and sound effects from their recipes, and Image Gen and Video Gen open
  pre-filled for one item.
- **Docker runs the Studio plugins too.** ComfyUI, Audio Foundry and Upscaling ship in the backend image, and
  ComfyUI installs from its plugin card on a machine that has none, so a new install gets video and the ComfyUI
  image models. What plugins build (ComfyUI, its models, plugin environments) lives on a volume and survives image
  updates, and the web app and API are published on this machine only, under Docker Compose and in the rootless
  Podman Quadlet units alike. Plugin services built on Flask, GPU Embedding among them, now start their own server
  in the containers, and GPU Embedding reports healthy with a note when no GPU is visible to it. The database runs on pgvector, `start-docker.sh` finds
  the GPU under Docker Desktop, and the screen agent is opt-in (thanks @patmansk, #350, #363, #385).
- **Installs without an NVIDIA GPU.** On a machine with AMD graphics or none, a fresh install keeps its model
  pull when Ollama's installer stumbles, chat names a missing model and how to get it, video says
  it needs a GPU, and with no image model installed, the error says the machine has no GPU for image generation
  instead of suggesting a Z-Image download. Chat gets a usable context window on an
  8 GB machine, and the CLI no longer resends a slow chat as a duplicate. AMD cards are measured through one
  shared `rocm-smi` probe (thanks @patmansk, #362).
- **GB10 and DGX Spark, code-ready.** A GPU that shares the machine's memory now counts that unified pool when
  Guaardvark judges training, picks a video model and routes cluster work. It has not yet been run on the hardware.
- **Changing pages no longer stops Ollama.** Going from Chat, Documents, Voice Chat, Film Crew or Music Video to a
  page that does not use Ollama stopped the Ollama start.sh had started, which cut chat for the Discord bot, the
  CLI, MCP and agents. A page change now stops only
  a plugin that page started itself, and never Ollama.
- **Network switches, named for what they do.** "Internet for code it runs" is now "+ Code it runs" beside Web
  access, and Web access or the kill switch turns it off too. "Network access" is now "Trust local network", since
  it decides which devices may skip the API key. The Interconnector has a status pill with Connect, Settings and
  Disconnect. A fresh install still starts with both network options off.
- **Chat reads long material.** Tool results too long for the window are kept whole and read on in parts, a
  notes pad and a reading log outlast the window, and the question stays in view when older turns are pruned.
  A new `scan` tool reads a whole long indexed document, or a file of Guaardvark's own code, for one question. A
  research mode with more steps is available behind `GUAARDVARK_RESEARCH_MODE=1`.
- **Chat plays the video it made** in the reply that asked for it, instead of only in the Studio.
- **Chat answers from your documents more carefully.** Without the optional reranker, passages far off the message's
  topic are left out, so one indexed note no longer turns up in every answer; on a large library the
  reranker still filters best. When Ollama refuses a document question sent through `guaardvark chat` or the REST chat
  API as too long, it is answered again from fewer passages instead of failing. Context windows are sized from
  measured costs for Qwen 3.5 models, and a model's window can be set by hand, e.g.
  `GUAARDVARK_NUM_CTX=gemma4:12b=32768` (thanks @patmansk, #383).
- **Cast and LoRA training.** Z-Image training claims the GPU from its measured peak and waits up to ten minutes
  for a busy card instead of failing at once. Props and places are described as what they are, each music-video
  cut can name its own Cast subjects through the API, several Cast LoRAs on one Z-Image render share the strength
  in chat, Image Gen, music videos and Film Crew, and a LoRA records the resolution it was actually trained at.
  The Z-Image trainer now trains on the timestep the renderer uses. A fresh Training libraries install imports
  again: pyarrow 26, which needs NumPy 2, is held back.
- **Songs as written.** ACE-Step 1.5 can send a song straight to the model, so the same text and seed give the same
  song, and a Polish step fills in tempo, key and length without rewriting the words. Audio Studio's "not running"
  banner has a Start button: it starts Audio Foundry, which stops again when you leave the page unless it was
  already running, and never while a song is queued or rendering.
- **Agent Screen.** Watch the agent in its own window with a live stream, and take the mouse and keyboard
  yourself. An unproven click gets a second look before it counts as done.
- **Backups.** The daily backup now fires on machines that are switched off at night, retention can be set in
  Manage Backups, and listing or downloading a backup needs this machine or the API key.
- **Also:** the progress footer now shows photo edits, identity renders and tool jobs; the Jobs page has new job
  cards, with start, stop and Edit in a row of their own; infographics queue like image batches; ComfyUI 0.43.0, with an option to run it from its own environment on a newer PyTorch; approved
  YouTube comments can go through YouTube's official API and the Discord bot has a public mode; editing the
  always-approved chat tools in Settings needs this machine or the API key, even with Trust local network on; the
  chat model switches only to a listed name, and llamacpp aliases are no longer offered or saved; a job with no
  prompt sends the model its description instead of only its name; a database the backend cannot reach is
  reported as unreachable instead of asking for a re-stamp; Diagnostics runs its tests away from the live database
  and queue; the Vision Pipeline reads vision support from Ollama; Spanish labels lost stray question marks; public
  docs were corrected in several places to match the product; and Dependabot's frontend and backend updates are in.

## 3.4.2 — PDFs, Office files and spreadsheets index again

- **Uploads of PDF, Word, PowerPoint and Excel files index again.** 3.4.0 began refusing files that
  hold binary bytes before the document reader saw them, so every PDF, DOCX, PPTX, XLSX, XLS, PPT and
  EPUB ended "Compiled or binary file: there is no text to read". Formats a reader parses go to that
  reader again; compiled files and unknown binaries are still refused (thanks @patmansk, #348).
- An arranged instrumental card composes in the Audio Studio; it was refused for its "unknown" sung
  language.
- A self-edit is looked up only by an id of the form Guaardvark gives it.

## 3.4.1 — A star request after your first finished render

- **The app asks for a GitHub star once you have made something.** About four seconds after your
  first image, video, upscale, film or LoRA finishes, a card in the tips corner asks for one;
  someone who only chats sees it on their third day of use instead. "Later" brings it back once,
  five days of use on; "Star on GitHub" or "Don't ask again" ends it. Turning tips off in
  Settings → General turns it off too. The button opens the project page in a new tab and nothing
  else is sent. A rebranded build never shows it.
- Settings → About labels its GitHub button "Star on GitHub", and both read in all 12 interface
  languages.

## 3.4.0 — Plan mode, a Guaardvark that reads and repairs its own code, and speech in chat

- **Plan mode.** `/plan`, or the plan tile in the chat box's feature grid, turns it on for a chat. Every
  request is looked into first with read-only tools: a question gets its answer, and anything that would
  make or change something (a file, an image, a video, code, the desktop, a memory) comes back as a plan
  card with the steps, the checks and the risks. Approve it, approve it with its actions allowed, keep
  planning, edit the steps or reject it. Approved steps run one at a time with live status; a step that
  fails pauses with Retry, Skip, Replan and Stop. Plan mode is offered on a model only after it passes the
  plan-mode test: gemma4:12b handled 168 of 192 held-out requests correctly over two runs. On a model below the
  line the toggle is off and gives its score. The old orchestrator is `/orchestrate`.
- **Guaardvark answers questions about its own code.** Ask where something lives or how it works, and it
  reads its source through the System Mapper, which now resolves imports correctly and answers `where`,
  `module`, `symbol`, `impact` and `route` queries. Every `file:line` it cites is checked against the file
  before you see it.
- **Self-edits come with a Revert button.** A change to Guaardvark's code is planned first, copies the files it
  touches to a restore point, then runs the syntax check, an import check and the tests that cover those
  files, and puts everything back if one fails. Revert sits on the chat card and on the Self-improvement
  page. No git knowledge needed.
- **Speech in chat.** "Say good morning out loud" plays the spoken line in the reply, through the Audio
  Foundry plugin. Songs stay on the Audio Studio page.
- **Limits on what a chat model can reach.** Python and JavaScript the model runs have no network unless
  "Internet for code it runs" is on in Settings → Chat. Web fetches go only to sites named in the chat or
  returned by a search made in it. A self-edit that names an outside host, imports a hosted AI client or turns off TLS checks always asks first, even inside an approved plan.
- **New default models.** A fresh install picks gemma4:12b when the graphics card has 12 GB (or a Mac has
  16 GB), qwen3.5:4b otherwise, and qwen3.5:2b on 4 GB boards such as a Raspberry Pi. On the plan-mode test
  llama3.2:1b, the old small default, scored 31 of 96 and qwen3.5:4b 67. Existing installs keep their model.
- **A feature grid in the chat box** opens image, video, files, analysis, plan mode and the rest from one
  icon.
- **The interface in eleven languages**, switched in Settings → General, and any other through
  `scripts/translate_locales.py`.
- **Also:** desktop control and recording on GNOME Wayland; projects read their code in place from their
  own folder; a banner offers a restart when the GPU faults; the Film Crew frames 16:9 by default, gives each
  character its own voice and plays the finished film; ACE-Step 1.5 songs are arranged before they render;
  Grok Build and Antigravity plugins; security updates for dompurify, pypdf, zod, cryptography and pillow.

## 3.3.0 — Reusable seeds, music videos paced to the song, and a Film Crew that finishes the film

- **Seeds you can reuse.** Image Gen and Video Gen have a Seed box; every picture shows its seed,
  and one click reuses it to get the same picture again (with prompt enhancement off).
- **Wan 2.2 14B image-to-video can end on a chosen frame.** Give it a first and a last picture and
  the clip travels from one to the other.
- **Music videos follow the song.** Cuts land on its bars and follow its loudness, with real
  sections, by default (`GUAARDVARK_MV_MUSIC_PACING=0` restores the old planner). Your story stays
  in order, clips whose frames flash are held back, and each run shows its progress, keeps its
  versions and files into a Project.
- **The Film Crew takes a script to a finished film.** A character can be cast as described
  (an off-screen voice, a crowd) without training; storyboards render shots that show props and
  places; a production can be wide, tall or square; every clip renders before the spoken lines, so
  a 16 GB card no longer runs out of memory mid-film; one score runs under the whole film; and
  the film is kept in the data folder.
- **Chat reads your documents before it says they don't cover something.** It gets whole
  passages, says when a search failed, re-indexes after an embedding model change, and keeps
  hybrid search while the embedder is loaded. gpt-oss works as a chat model.
- **Swarms launch from chat and over MCP;** unnamed tasks run locally and agents stop after two
  hours.
- **Social Accounts.** Posts wait for a person, can be edited before approval and scheduled, and
  can go to your own LinkedIn through its official API.
- **Training:** Build from folder, and Export to Ollama through GGUF with the converter installed
  on a click.
- **Works offline more of the time.** The browser tools, outreach drafting and the self-test
  follow the web-access switch; start-up makes fewer downloads; face restore loads only installed
  weights.
- Bulk Import around a drop zone, a device profile from this machine, upscales that start their
  own service and take their turn on the GPU, and fixes from crawling every page and sweeping the
  logs.
- **Each Interconnector machine joins with its own key.** A client enrols with the fleet key and
  waits on the master until you approve its key fingerprint in Settings → Interconnector; every
  request between machines is then signed, and directives are taken only from the master. After
  you update a master, click "Allow for 48 hours" in Settings → Interconnector so its existing
  clients can still sync the old way and fetch the update; update and restart each one, then
  approve it on the master.
- **The Interconnector's settings and fleet controls need this machine or the API key**, also
  while Network access is on. A new fleet key is shown only on the master itself.
- Approving held files or entity changes applies them as chosen, or leaves them pending and says
  why; a partial approval with nothing ticked applies nothing.
- An outreach draft graded by another build of the drafter's model family (gemma4:12b grading
  gemma4:e2b drafts) is marked not independent, as one graded by the drafter's own build already
  was.

## 3.2.2 — Ready for the official MCP Registry

- **Guaardvark's MCP server can be listed in the official MCP Registry** as
  `io.github.guaardvark/guaardvark`. The PyPI page carries the ownership line the registry checks,
  and `server.json` describes the server: `uvx guaardvark mcp serve` over stdio, which needs
  Guaardvark installed on the same machine. No other changes from 3.2.1.

## 3.2.1 — Code Editor works offline and saves safely; Audio Studio fits on the card

- **The Code Editor loads offline.** Its editor came from a public CDN on every visit; it now
  ships with Guaardvark, so the page works with no internet and makes no outside request.
- **Code Editor saves never overwrite a document with the wrong text.** A file that has not
  finished loading, or failed to, cannot be saved; library documents save by id; each tab keeps
  its own undo history; a save marks only the text it sent as saved. Run, Format and Debug reach
  the backend, the card's play button runs the code, questions to the assistant show once, and a
  new tab renamed before its first save keeps its name.
- **Audio Studio fits on the card.** With an API key set, Audio Studio and the swarm now send it
  when they ask for graphics memory, so the chat model steps aside for music instead of the
  render running out of memory. Audio Studio also unloads its own idle models before a load
  that would not fit.
- **FX Lab works after Install.** Stable Audio Open loads the files Install wrote, instead of
  asking to be installed again.
- FX Lab keeps its own length setting, Download saves the clip, a finished job keeps the type it
  started with in the progress footer, and the Code Editor's name fields take typing when they
  open.

## 3.2.0 — Qwen-Image 2.1, ComfyUI updates from the Plugins page, and Rules that reach chat

- **Qwen-Image 2.1** text-to-image through ComfyUI 0.37 or newer. Add Model accepts Qwen-Image 2.1
  repos (`.safetensors`); installing a user ComfyUI model also fetches the text encoder and VAE
  its graph needs. Qwen Research License: non-commercial research and evaluation only.
- **Update ComfyUI from the Plugins page.** The ComfyUI card shows the installed version and
  offers an update to a pinned release (0.39.0): it downloads only when clicked, keeps models,
  custom nodes and settings, checks the new version answers, and switches back on its own if any
  step fails. Restore and Repair are on the same card. Fresh installs keep their current pin.
- **Rules reach chat.** With Settings → Rules on, the persona and the active rules from the Rules
  page go into every chat turn and a change applies to the next message; with it off (the
  default) chat uses the built-in prompt, and loading a rule bundle says so. The Rules page shows
  the real count, loads past the first page and keeps a rule's level and type when edited.
- **Bulk Import is safe by default.** It copies unless moving is ticked, and never takes hidden
  folders or files, credential files (keys, `.pem`, `credentials`), Guaardvark's own data folder
  or its backups. Folder pickers stay inside the home folder, uploads, mounted drives and
  `GUAARDVARK_ALLOWED_PATHS`, and show the home folder as `~`.
- **Pages say what they do.** Image Gen (Auto follows the Stills model chosen in Settings), Video
  Gen, Files, Media Library, Plugins, Agent Tools and Agent Memory, uploads and voice replies
  report what really runs, and their buttons do what they are labelled.
- **Code Editor asks the model only when told to.** AI hover and real-time analysis are opt-in;
  Validate is a real syntax check.
- **Chat keeps every picture.** All attached pictures reach the model and survive a reload, and
  Stop halts descriptions.
- Audio Studio shows a result's file name instead of its server path; user-added image models
  follow their family's settings rules; Manage Image Models shows real download sizes for
  ComfyUI models; the image editor's Save dialog opens above the editor.

## 3.1.0 — References for MiniMax H3, Sana Sprint, and an interface you can find your way around

- **Video Gen takes References.** A third input next to Text and Image builds a board of
  pictures, clips and voice for MiniMax H3 Reference, and start/end frames get an end-frame tile
  with the Files picker. Boards are checked against the card's measured budget before they queue;
  one that does not fit is refused with the reason.
- **Sana Sprint** joins the offline image models: fast stills, priced by each model's measured
  peak.
- **Getting around.** First-run "Did you know" tips and a guide to the interface
  (`docs/interface.md`). Drag files into Files, chat or the Video Editor bin; right-click menus
  on Files and Notes; resize handles and one drop placeholder on every card page; Always approve
  on chat tool cards.
- **Keep ready** holds the chat model in memory and steps it aside for GPU work. Off by default.
- **Settings → Access** has a Network access switch (off by default) and the chat model list
  offers Start Ollama when Ollama is off.
- **Speech to text** uses the Whisper model chosen in Settings, works with PyAV 19, and runs on
  the CPU when CTranslate2 cannot use the card.
- **Image, upscaling, reranker and Studio models download only behind an Install button**, never
  on first use.
- **Smaller cards:** SD and SDXL render on 8 GB cards, and LoRA training is offered only for
  installed base models.
- **Outreach posts only what it can confirm on the page.** Connections answer this machine only
  without a key and hold publishes for approval; the proxy's own X-Forwarded-For entry is the one
  trusted.
- **Discord voice** hears end-to-end encrypted calls and replies in an installed voice.

## 3.0.1 — Video renders run to the end

- **Video renders are no longer marked lost mid-render.** The check for whether ComfyUI is
  running imported a name that does not exist, so it always failed: every video render in
  progress was recorded as "ComfyUI connection lost — job orphaned", and an active render did
  not stop ComfyUI from being shut down. A ComfyUI that is busy loading a model is also no
  longer taken for one that has stopped.
- **An update no longer leaves a white error page.** The web UI holds its live reloads while an
  Interconnector sync is writing files, reloads once when it finishes, and says when the backend
  needs a restart.
- **Image and video generation:** the gallery refreshes on its own, a renamed video keeps
  playing, LoRAs are offered only for the models they fit, and the progress bar shows image and
  video jobs side by side.
- **One microphone for the whole app** sits in the top bar; Voice becomes a status and settings
  page.
- **The CLI shows what it is doing** while a reply is prepared. `GUAARDVARK_NO_SPINNER=1` turns
  it off.
- **`scripts/video_box_fingerprint.py`** records a machine's video models and render graph so two
  installs can be compared when one renders differently.

## 3.0.0 — An inbound guard, agents that act on what they see, and Docker on a fresh Ubuntu

Guaardvark 3.0 reads code before it lands, keeps every outbound path behind your say-so, and
makes the agents act instead of narrate: they run tools from a request for them, claim done only
when the screen shows it, and ask before anything public. The Docker install was walked through
on a freshly installed Ubuntu and fixed where a new user would have stopped.

### Upgrading

- **Docker:** run `./start-docker.sh` (add `--gpu` for NVIDIA) again. It rebuilds the images, gives
  Redis a password, keeps an existing database's password, and the containers now restart after a
  reboot. `--gpu` needs NVIDIA Container Toolkit; INSTALL.md has the steps.
- **API key:** running tools, automation, backups and restarts from another device needs the
  install's API key (Settings → API key). The Guaardvark machine itself needs nothing.
- **Agent recipes** that leave their safety bounds are not loaded (see below). The stock library
  is inside them.
- **AutoResearch** nightly runs need an independent judge model and refuse without one.
- **Code Search (zvec-grep):** press its Install again to pick up the patched dependencies.
- **Contributors:** agent instructions, recipes, rule and lesson bundles are maintainer-written;
  a pull request from a fork that changes them fails the inbound check. Open an issue instead.

### New since the notes below

- **Docker installs on a fresh Ubuntu.** A clean clone builds again; `./start-docker.sh` says
  which prerequisite is missing (Docker, Compose, the `docker` group, NVIDIA Container Toolkit)
  before it builds anything; `--gpu` builds PyTorch for your card, GTX 10 series and newer; the
  backend reaches Ollama inside Docker; the health check reports the real version.
- **Agent recipes have safety bounds.** A recipe runs before any model reads the request, so one
  that claims everyday messages, types fixed text other than an address, presses terminal or
  developer-tools keys, or clicks something that spends, deletes or grants is refused at load.
- **Browser recipes:** next and previous tab, zoom in and out, and bookmark this page (thanks
  @bibhacodex, #252). Recipe clicks point with the task's own vision model, "go to the … page"
  opens this install's web UI port, and the agent's browser starts on a blank page.
- **Agents act.** An agent run's first message asks for action, not a plan; agents get their
  instructions once and the right tools, ask before gated tools, and the screen agent claims done
  only when the screen shows it.
- **Chat goes where you meant.** Ordinary questions stay in chat; images, video, Film Crew and photo
  tools start only from a request for them; a reply that merely names a tool no longer runs it.
  Current-information questions get a **Search the web for this** offer instead of a silent search.
- **Remembering carries across chats.** "remember …", "from now on …" and "for future reference …"
  apply to every chat, not only the one they were said in.
- **Training runs end to end.** Add Dataset works, a training job runs from the page, the result is
  measured against its base and held if it is worse (you can still export it), and the training
  libraries install from Settings on a click.
- **AutoResearch reports what it measured** and refuses runs it cannot measure.
- **The self-check** every six hours tries, verifies and stages fixes for your review; it never
  applies one on its own.
- **Outreach has one stop** for all public posting, needs a second check that actually ran, and
  counts a post only when the page shows it.
- **Right-click menus** across the app, Settings explanations in hover help, and **Esc** stops a
  running reply in the web chat and the CLI.
- **Cast:** import LoRAs trained elsewhere (thanks @Carol-zolet, #253, #303) and keep one per
  base model (#300); the identity score is earned from the images. Z-Image through ComfyUI is an
  opt-in route (thanks @kwiksher, #197).
- **Code Search (zvec-grep):** patched simple-git, MCP SDK and sharp under zvec-grep 0.2.2.
- **Image model stays loaded between batches** if you switch it on.

### Earlier in this cycle

- **Docker installs get their own database and queue passwords.** The first `./start-docker.sh`
  writes random `GUAARDVARK_POSTGRES_PASSWORD` and `GUAARDVARK_REDIS_PASSWORD` into `.env`, and
  Redis now requires its password. A database created before this keeps its password; INSTALL.md
  shows how to change it.
- **ARM machines with an NVIDIA GPU are sized as GPU machines.** A GB10 machine (DGX Spark and
  similar) reports no VRAM figure because its GPU shares the system memory; Guaardvark now finds
  that GPU, uses the shared memory for Ollama's settings, and starts it on the standard chat
  model instead of the 1B model meant for boards like the Raspberry Pi.
- **ACE-Step 1.5 is an optional music model.** Audio Studio → Manage models lists it with an
  Install button that downloads its weights (9.4 GB, MIT license, pinned revision) into
  `data/models/ace-step-1.5/` and builds its own Python environment from the pinned 1.5 release;
  nothing is fetched until then. Once installed, the Music model picker, the REST route and the
  `generate_music` tool (`model: "ace-step-1.5"`) can use it. ACE-Step v1 stays the default.
- **Nothing leaves the machine just because a page opened.** The web UI's Lato and Raleway fonts
  ship with the app instead of loading from Google Fonts, and the image pages no longer ask
  Hugging Face about every model that is not installed: Manage models has **Check access**, which
  asks on your click and never sends your HF_TOKEN (Install still uses it). No backend request
  sends a login saved in `~/.netrc`.
- **Uncle Claude runs on a schedule only if you say so.** With an Anthropic key set, the
  twice-daily advice and the servo-change reviews now also need Settings → Uncle Claude →
  **Scheduled sends** (off). Uncle Claude's routes, like the staged-fix routes, refuse other
  devices without the API key.
- **Outreach posts wait for you.** Supervised mode is on unless you switch it off, and waiting
  drafts, held code changes and publishes all sit on **Approvals**, each in its own tab; approving
  a held code change applies it.
- **Every outbound path is listed** in `scripts/inbound_guard/egress.json`. The inbound guard
  holds new code that reaches a host no path declares and reports any outbound switch that turns
  on; the security check lists the paths that are on.
- **An inbound guard reads code before it lands.** `scripts/check_inbound.py` is the
  counterpart of the portability guard: it reads the lines a change adds and says whether
  they may land, should be held for a person to read, or must be refused. It looks at
  edits to the guards, CI and security policy; agent instructions; hosted AI and telemetry
  clients, new outside hosts and TLS checks turned off; code that runs text or unpickles;
  hidden characters and encoded strings; new or unpinned dependencies; and symlinks,
  pickles and binaries. Pull requests get a report-only check that uses the base branch's
  copy. In a clone, `scripts/install_hooks.sh` installs both guards' hooks; the inbound one
  is off until `git config inboundguard.mode observe` (record what fetches, merges and
  cherry-picks bring to `main`) or `enforce` (also refuse a held merge until that exact
  change is approved).
- **Settings → Agents → Inbound guard.** One switch (Off / Observe / Enforce) for the guard inside
  the product too: edits Guaardvark makes to its own code, the code editor's file actions, swarm
  merges, generated-code tasks and backup restores are read before they land, and in Enforce a
  risky edit waits as a pending fix with the findings beside its diff. A source watch sweeps the
  checkout every ten minutes for changes that came in any other way, and an Interconnector master
  holds back files that are waiting for review. Extensions can add checks through
  `extensions/<id>/inbound_guard.py`.
- **Starting a background task no longer hangs when Redis is down.** A request that hands work to
  the Celery worker (indexing, a Film Crew or music video step, a training job, Cast samples, a
  timeline render, a bulk import) waited 19 s and then failed with Celery's "The Celery application
  must be restarted" when Redis was stopped, and for minutes when Redis's address did not answer.
  Sending now gives up within about half a second (Redis stopped) or 7 s (no answer), and says which
  task was not started and that Redis is not reachable. Routes answer 503 `task_queue_unreachable`.
  Film Crew and music video steps that move a project forward answer as before, with
  `dispatched: false` and a `warning`, and resume when Guaardvark restarts. A training export,
  import or resume puts the job back as it was instead of marking a finished job failed; parse and
  filter jobs are marked failed with the reason instead of sitting at pending; an indexed document
  is marked ERROR (Resume pending indexing re-queues it) instead of staying INDEXING; Cast sample
  runs, renders and bulk imports close their progress entry with the reason. Workers still wait for
  Redis as long as it takes and still retry storing a result for about 20 s.
- **The web UI says when background work did not start.** A Film Crew or music video step that
  was saved but not queued shows its warning on that production or music video (creating it,
  re-dispatching, confirming casting, approving, re-analyzing, re-planning, regenerating a shot);
  casting stops at a subject whose LoRA training was not queued. Any request Redis did not take
  shows "Not started: Guaardvark's background queue (Redis) is not reachable", with the advice to
  run `./start.sh` on the Guaardvark machine, instead of an internal task name.
- **`flask celery-health` answers in one line.** It prints `up: <answer>`, or `down: <reason>` and
  exits 1: Redis not reachable, or no worker answered the ping within 5 s. With Redis stopped it
  printed a traceback.
- **`GET /api/settings/security/check` works.** It imported a module that does not exist and
  answered 500 every time. It now reports, without returning any key, whether an API key is set,
  tool-endpoint protection, the Host and origin checks, debug mode, web access, tool file access,
  and the addresses the backend, web UI, Redis, PostgreSQL and each plugin listen on, with a
  warning for any of the others that other machines can reach.
- **`GET /api/generate/status?job_id=…` works.** It called a progress method that did not exist and
  answered 500 every time. It now answers the job's status, progress and message (live while the
  backend tracks the job, from its progress record otherwise) and 404 for an id nothing knows.
  `GET /api/jobs/unified:<id>`, which `guaardvark job status` uses, also never found a live progress job;
  it does now.
- **A failed background task now shows its reason instead of sitting at 0 %.** An earlier release
  said so, but the worker's handler for it was connected in a way Python discarded at once, so it
  never ran. It is kept now, as is the worker's runtime-audit flush on shutdown.
- **The backend answers only to this install's names.** A site can point its DNS name at the
  Guaardvark machine's address after its page has loaded (DNS rebinding). The browser then treats
  the backend as that site's own, so the page could read every reply and, from the Guaardvark
  machine, use the routes that trust it. The frontend port already refused unknown names; the
  backend port now does too. A request addressed to anything but an IP address, `localhost`, this
  machine's hostname (its first part, `<first part>.local`), a name in `VITE_ALLOWED_HOSTS`, or the
  host of `VITE_FRONTEND_URL` or of an origin in `GUAARDVARK_CORS_ORIGINS` is refused with HTTP 421
  `host_not_allowed` before any route or Socket.IO sees it. The web UI, the CLI, the MCP server,
  plugins, and Interconnector and cluster calls by IP address are unaffected. Reaching the backend
  by another DNS name (`gpubox.lan`, a Tailscale name, an Interconnector master URL written with
  such a name, Docker opened at a name) needs that address in `GUAARDVARK_CORS_ORIGINS`, and the
  refusal says which. Under Docker the backend also answers to `backend`, its name on the compose
  network.
- **Every other server Guaardvark starts answers only to this machine's names too.** A page
  re-pointed at 127.0.0.1 could drive the plugin ports directly: queue ComfyUI workflows and read
  its outputs, turn on the Vision Pipeline's camera, run Audio Foundry, Video Editor or upscaling
  jobs. Audio Foundry, upscaling, swarm, Video Editor, Vision Pipeline, GPU Embedding, the Discord
  bot's health port, the MCP server's HTTP transport, the reboot log and the CLI's lite server now
  apply the backend's Host rule (421 `host_not_allowed`), with the same settings. ComfyUI gets it
  from a Guaardvark extension in `plugins/comfyui/guaardvark_nodes/`, loaded through
  `guaardvark_model_paths.yaml`; ComfyUI itself is unchanged and the ComfyUI link on the video
  page still opens. Restart each plugin to pick this up.
- **No plugin reply carries a token any more.** Upscaling's and the Vision Pipeline's `/health`
  replies held the bearer token their protected routes check, and the backend passed the
  upscaling one on to any browser at `/api/upscaling/health` and `/api/plugins/<id>/health`. The
  token now lives in `data/.upscaling_internal_secret` and `data/.vision_pipeline_internal_secret`
  (readable by your user only), which the plugin and the backend both read; health replies report
  status only. The backend also masks any credential-named field in a plugin health reply it
  relays. Restart the upscaling and Vision Pipeline plugins after updating, or their protected
  routes refuse the backend's calls until you do.
- **Upscaling and the Vision Pipeline answer only the backend.** Every route but `/health` now
  needs the plugin's token, as the swarm's routes already did: before, only their write routes
  did, and anything on the machine could list upscale jobs (with their file paths), read the
  camera's latest frame and scene, or start and stop the camera. The backend sends the token on
  every call (the Upscaling page, the Plugins page's camera buttons, chat's vision context, the
  GPU notices), so nothing changes in the UI; no page loads these plugins directly.
- **Docker publishes PostgreSQL, Redis and Ollama on 127.0.0.1 only.** `docker-compose.yml`
  published all three on every interface of the Docker host, so anyone on the network could log
  in to the database with the stock password, queue Celery tasks through Redis, or use Ollama.
  The backend reaches them inside Docker's network and is unaffected; tools on the host (`psql`,
  `redis-cli`, `ollama`) still connect at `127.0.0.1`. The Web UI and API ports are unchanged.
  `GUAARDVARK_POSTGRES_PUBLISH_HOST`, `GUAARDVARK_REDIS_PUBLISH_HOST` and
  `GUAARDVARK_OLLAMA_PUBLISH_HOST` in `.env` publish one more widely on purpose (INSTALL.md,
  Docker, "Ports").
- **The web terminal listens on 127.0.0.1.** `scripts/terminal_server.sh` started ttyd, a writable
  shell, on every interface. It now listens on `127.0.0.1` (`GUAARDVARK_TERMINAL_INTERFACE` opens
  it), refuses a websocket opened by a page from another origin (`--check-origin`), and writes its
  per-install password file unreadable to others from the moment it is created.
- **The Vision Pipeline, Video Editor and the Discord bot's health port listen on 127.0.0.1.** They
  listened on every interface with no login, so anyone on the network could start the camera and
  read its frames, or run editor jobs. Every caller is the backend on the same machine.
  `GUAARDVARK_VISION_PIPELINE_HOST`, `GUAARDVARK_VIDEO_EDITOR_HOST` and `DISCORD_HEALTH_HOST` open
  them deliberately (INSTALL.md, "Plugin servers and the network"). The Video Editor also stopped
  letting any web page read its replies (it answered every origin with CORS).
- **A GET or HEAD request no longer changes anything.** Any web page can make a browser send
  either without asking, and both are let through by design. `HEAD /api/enhanced-chat/history/all`
  deleted all chat history; only `DELETE` does now. Settings → Test LLM
  (`/api/meta/test-llm`), the diagnostics export, the quality scorecard (`guaardvark quality scorecard`,
  `scripts/quality_gate.py --mode full`) and `/api/simple-chat/health` ran the model on a GET and now
  take POST. The three under `/api/meta` then need the Guaardvark machine or the API key, like other
  `/api/meta` actions; the script sends `GUAARDVARK_API_KEY` from its environment. The
  Interconnector heartbeat takes POST
  only, as its callers already sent. Opening a chat no longer creates an empty session (its first
  message does), the memory recall debug view no longer counts as a recall, video batch and merged
  CSV downloads no longer leave a file in the temp directory each time, and the System Map reads an
  uploaded code repository without running its code.
- **Cast: a character's voice is picked from a list.** The Overview's free-text "Voice ID" let a
  typo become an id that renders drop. It is now a list of Audio Foundry's voices, grouped as in
  the Audio Studio, with "Default voice" first; voices that are not installed say so and link to
  Audio Studio → Manage models. A saved id that is not a voice is shown as invalid until another
  is picked, and is never changed on its own. Cloned voices are not offered: a Cast member has no
  reference clip to clone from. `GET /api/audio-foundry/voices` now answers while Audio Foundry is
  stopped, from the catalog in the checkout, with `plugin_running: false`.
- **Cast: unsaved edits are no longer wiped by the page's refresh.** The Cast member page reloaded
  the member every 30 seconds, and every 5 seconds while samples generated or a LoRA trained, and
  reset the Overview and training-settings forms each time, so a name, description, voice, bible
  or hyperparameter left unsaved was lost. A refresh now updates only the fields the person has
  not touched. When a field being edited was saved with another value elsewhere, the page says so
  and offers *Reload* or *Keep mine* instead of choosing. The Overview's Save sends only the changed
  fields, and leaving the page with unsaved edits asks first (links, the page's back arrow, closing
  or reloading the tab; the browser's own Back button is not covered). The page now polls only while training or
  sample generation is under way, and refreshes when its tab is shown again.
- **Film Crew: the "Regenerate shot" dialog survives the storyboard refresh.** The refresh that
  runs for a minute after a shot regen replaced the storyboard with a spinner every 5 seconds,
  closing a regen dialog opened for the next shot and losing its prompt. It now refreshes in place.
- **Cast: saving training settings or training keeps the identity sync.** Both replaced the cast
  member's stored settings with the six hyperparameters, dropping the "grounded from photos" flag,
  the vision tags and marks, the class token, the manual-edit flag and the post-train smoke score.
  The Overview then warned that the bible might not match the photos, and every Train re-ran the
  vision sync from the photos and rewrote the bible. The hyperparameters are now merged into the
  stored settings. Train also stores the settings it was started with when no identity sync runs.
- **Music Video: unsaved plan edits survive a change saved elsewhere.** When any cut's prompt or
  the treatment changed on the server (another tab, an agent), the next 5-second refresh threw
  away every unsaved prompt and treatment edit. Now only untouched fields update, and an edited
  field changed elsewhere shows *Reload* / *Keep mine*. Save sends only the changed fields and
  keeps the edits if it fails. Regenerate asks before discarding edits. Approving, opening
  another video, or leaving the page with unsaved edits asks first. *Regen this storyboard* uses
  the cut's edited prompt, as its caption said.
- **Interconnector: typing in the client settings no longer contacts the master.** On an enabled
  client node, every keystroke in Node Name, Master Server Address or Master API Key re-registered
  with the master using the half-typed value, sending the API key to partial addresses such as
  `ht` or `http://10.0.0`. Registration and the heartbeat now follow the saved configuration and
  re-register when it is saved.
- **Interconnector: auto-sync settings take effect on Save, and each registration is sent once.**
  Turning on Enable Auto-Sync, or changing its interval or entities, started syncing from the
  form, before Save or Cancel. Auto-sync now follows the saved configuration. Opening the
  settings registered a client node with the master twice (three times when the master handed
  back a new node id) and saving registered it twice; each now registers once.
- **Training → Demonstrations: unsaved steps edits are kept.** Collapsing a row or pressing the
  list's refresh button discarded the steps being edited, and after *Save Steps* re-opening the
  row showed the steps from before the save. Edits now stay until saved, a refresh updates only
  rows without edits, steps changed elsewhere under an edit are reported and the edit is kept,
  and a save updates the list.
- **Training → Demonstrations: Save Steps keeps click positions.** The steps editor shows a
  click's position as `"coordinates": [x, y]`, but saving read only `coordinates_x` /
  `coordinates_y`, so every save erased the recorded positions (replay finds its targets by
  vision and was not affected; the stored record of where each click landed was). `PUT
  /api/agent-control/learn/demonstrations/<id>/steps` now takes either shape, and refuses
  coordinates that are not `[x, y]` or null without changing anything.
- **Audio Studio: withdraw consent for a voice clip, or delete it.** "Manage imported clips" under
  the reference clip lists each clip and whether consent is recorded. *Withdraw consent* removes
  the record and keeps the clip, which is not cloned again until consent is confirmed; *Delete
  clip* removes the clip and its record. A clone already running finishes; one still waiting to
  start is refused. Deleting needs the Guaardvark machine or the API key, like the Cast Library's
  deletes; withdrawing is as open as giving consent. Deleting `me` no longer also deletes
  `me.v2.wav`, clips renamed on import (`me (2).wav`) can be played and confirmed, and a new import
  never inherits the consent of a clip removed under the same name.
- **Chatterbox's own voice stays its own after a clone.** Chatterbox kept the last cloned voice as
  its default, so a later voiceover without a reference clip (the Audio Studio's default voice, a
  Film Crew character without a voice) spoke in that clone's voice, even after its consent was
  withdrawn, until the model unloaded. The stock voice now comes back after every generation, and
  a clone reads its clip once rather than once per chunk.
- **Only Guaardvark's own pages can read its replies.** A web page served from any device on the
  local network (any 192.168.x, 10.x or 172.16–31.x address, on any port) could call the backend
  and read what it answered. Browsers are now answered only for this install's own pages: its
  frontend and backend ports on this machine's names and addresses (`localhost`, its IP addresses,
  its hostname and `<hostname>.local`), `VITE_FRONTEND_URL`, and origins listed in the new
  `GUAARDVARK_CORS_ORIGINS` for a reverse proxy or another name. Other local ports (3000, 5175)
  count only when one is this install's `VITE_PORT`. Socket.IO uses the same list, so the UI
  opened at the machine's LAN address from a phone or another computer now gets live chat,
  progress and voice; its connection was refused before. The Interconnector's status, register
  and heartbeat routes still accept any private-network page, which is how a client node's
  Settings page reaches its master.
- **Pages on other sites cannot change anything.** A page on any website open in a browser on
  the Guaardvark machine (or on any device the backend answers) could make that browser send a
  form-style POST to the backend, and routes that trust the Guaardvark machine would act on it.
  Every request other than GET, HEAD and OPTIONS is now refused with `cross_site_request` when the
  browser says it came from a page that is not this install's (its `Origin`, an `Origin: null`, or
  `Sec-Fetch-Site: cross-site` with no `Origin`). The web UI under any name it is reached by, the
  CLI, the MCP server, scripts and calls between machines are unaffected, and a client node's
  Settings page still registers with its master.
- **Restarting Guaardvark needs this machine or the API key**, like the other protected actions.
  From another device the restart dialog says to enter the key in Settings → API key instead of
  restarting.
- **A browser preflight no longer needs the API key.** Once a key existed, a UI built with an
  absolute `VITE_API_BASE_URL` could not call protected routes: the browser's CORS preflight
  (an OPTIONS request, which never carries a key or cookie) was refused, so the real request was
  never sent. OPTIONS requests that Flask answers itself now pass; the request that follows still
  needs the key or a signed-in browser.
- **The restart log server answers only this install's pages.** During a restart from Settings
  the log shown on the page came from a small server that listened on every network address,
  let any web page read the restart log, and had a `/shutdown` link that did not stop it but kept
  the process from ever exiting. It now listens on this machine only, only Guaardvark's own
  pages can read the log, and `POST /shutdown` stops it.
- **`start.sh` stops when run as root.** With `sudo`, the install landed under `/root` and left
  files the normal user could not write. It now says to run it as your normal user; it asks
  for your password itself when it installs system packages. Machines where root is the only
  account set `GUAARDVARK_ALLOW_ROOT=1`.
- **More credential files are off limits to the agent's file and code tools.** Added to the names
  they refuse to read, list or grep: `*.env`, `.npmrc`, `.pypirc`, `*.ppk`, `*.jks`, `*.keystore`,
  `*.secret`, `client_secret*.json` and dot-files with "secret" in the name.
- **The System Mapper maps what git lists.** In a git checkout `map_codebase` and the System Map
  page survey tracked files plus untracked files git does not ignore, and no longer count ignored
  local folders such as scratch copies and worktrees. On a workstation holding about 49,000 such
  `.py` copies the static analysis of the whole checkout went from 270 s to 9 s; a fresh clone
  maps the same files as before. Outside a git checkout the folder is walked as before.
- **Running tools and automation needs the Guaardvark machine or the API key.**
  `/api/tools/execute`, `/api/tools/jobs/` and `/api/automation/*` answered every device on the
  network. They now answer the Guaardvark machine itself, or a client that sends
  `GUAARDVARK_API_KEY`. `GUAARDVARK_PROTECT_TOOL_ENDPOINTS=false` brings back the old behavior.
- **API key in Settings.** Pasting this install's key into Settings → API key signs the browser in:
  the backend answers with an HttpOnly, SameSite=Strict cookie holding a token derived from the key,
  so the page never keeps the key and a script in it cannot read the sign-in. On the Guaardvark
  machine the panel creates the key (shown once, saved in `.env`, working at once without a
  restart); a signed-in browser replaces or removes it, which signs every other browser out. Once a
  key exists every device needs it, the Guaardvark machine included. Pages that are refused (Tools,
  MCP Servers, and the rest through one notice) say what to do and link there.
- **Agent screenshots are served by signed links.** `/api/tools/screenshots/` answered any device
  that guessed a capture's name. Chat now shows each capture through a link signed for that one
  file, which works on every device; anything else needs the Guaardvark machine or the key.
  Deleting `data/.screenshot_url_secret` revokes every link; saved chats keep their pictures.
- **The CLI and MCP server on the Guaardvark machine find the key in `.env`.** A key created or
  replaced in Settings works for them at once, without copying it into their environment.
- **Docker: the first `./start-docker.sh` creates the API key** in `.env` next to
  `docker-compose.yml` and prints it for Settings → API key, since under Docker no browser counts
  as the Guaardvark machine. API URLs ending in `.png`, `.svg` and the like now reach the backend
  instead of nginx's static files.

## 2.9.3 — The command line does what it says, agents make music and voice, outpaint fills the frame

- **Command line.** `jobs watch` and `jobs status`, `tasks info`, `rag status|query|entities`,
  `/ingest`, `audio music`, `swarm run` (and a new `swarm templates`), `lessons`, the `outreach`
  subcommands, `/tool` and `/edit` now do what their help says. `search` shows the reranker's
  scores and says when it did not run; `/imagine` and chat draw the pictures they make right in
  terminals that show images (kitty); `images generate --from-file` and `videos generate --save`
  are new; `status`, `models list|active` and `setup` read the reply's data instead of its message.
  `search --json` now returns `results` (each passage with its source, page and score) and
  `retrieval`, where it returned an answer before; `ask` is the command that answers.
- **MCP for coding agents.** `guaardvark mcp serve` works from any folder, so a client can launch
  it anywhere. `guaardvark mcp install` adds Codex, Antigravity and opencode (and `--skills`).
  Two new tools, `generate_music` and `generate_speech`, run on Audio Foundry while it is running,
  with no network. `get_generation_status` can wait up to 50 s for a job and knows audio jobs; the
  photo-edit tools take the image links other tools return; every list parameter declares what it
  holds, which Gemini-based clients require.
- **Tool hardening.** fetch_url and analyze_website fetch only public addresses, checked when they
  connect; the code tools, codegen, analyze_code and process_file stay inside the install and
  refuse key and ignored files. Failed MCP results lead with the error, a null argument takes the
  published default, and a retry with the same idempotency key does not run twice. The WordPress
  and bulk CSV tools produce real output (bulk CSVs no longer double their quotes); memory,
  document and repository tools say what they return; media tools leave your own players alone.
- **Install.** `start.sh` requires Node 20.19+ or 22.12+ (Vite 8). On Linux it installs Node 22 to
  `~/.local/node` when the system Node is older; the previous fallback installed 20.18.0, which
  broke the frontend build (#255). Frontend packages are reinstalled when Node changes, a failed
  frontend build is reported, and a fresh clone no longer runs an early build that can only fail.
  `stop.sh` and the ComfyUI plugin stop only a ComfyUI started from this install, leaving one you
  run separately alone.
- **Fixes.** Outpaint fills the new border instead of returning the picture between grey bars.
  ACE-Step music loads in half precision and fits a 16 GB card. Reading free VRAM no longer opens a
  CUDA context in every process. An uploaded file's indexing job finishes instead of staying
  active. Chat's direct-tool reply carries the files it made. The CLA check accepts a sign-off
  with a trailing line break.

## 2.9.2 — MCP tools in chat, video that starts its own engine, and answers instead of refusals

- **MCP client, rebuilt on the official SDK.** One session per server with health pings, crash
  detection and clean teardown; paginated tool catalogs that refresh on `list_changed`;
  schema-validated arguments, `isError` handling, resources, prompts, an audit log, and each
  server's stderr in `logs/mcp/<server>.log`. `data/config/mcp_servers.json` accepts the Claude
  Desktop `mcpServers` shape. Only local stdio servers are accepted, and a server's process gets a
  minimal environment (no database URL or API keys unless mapped).
- **MCP tools are chat tools.** Each connected server's tools register as
  `mcp__<server>__<tool>` with their real schemas. A tool the server policy gates (a destructive
  hint, a mutating name, `confirmTools`) asks through the chat's approval card and refuses on any
  path that did not ask; `denyTools` are never offered. Resources and prompts get their own tools.
  A server entry can set `fixedArgs` (with `${VAR}` expansion) for a parameter such as a workspace
  root, which the model is then never asked for. Proxy calls no longer pass the chat message and
  project path to the server.
- **Managing MCP servers.** A new MCP Servers page, linked from Settings → Agents, shows each
  server's status, its tools and their policy, its stderr and recent activity, and adds, edits or
  removes local servers. REST routes under `/api/automation/mcp/` and a `guaardvark mcp client` command
  group do the same; writes to the server config answer localhost or the API key only.
- **Tool fixes and containment.** generate_bulk_csv uses the topic, row count and client it is
  given and reports a failure instead of "queued"; media volume 0 sets the volume; gui_hotkey
  takes "ctrl+c"; string parameters stay strings. system_command refuses `find -exec`/`-delete`
  and credential files, generated file names stay inside the output folder, and tool output
  reaching the model is capped. Settings → Agents → File access adds an opt-in "Project folder
  only" switch for system_command and codegen. `GUAARDVARK_PROTECT_TOOL_ENDPOINTS=true` closes
  `/api/automation/*` and `/api/tools/execute` to other hosts without the API key.
- **Chat answers general questions.** With documents indexed, chat attached the top passages to
  every question and refused whatever they did not answer. Passages the reranker rates unrelated
  are now dropped (a floor of 0.30 for bge-reranker-v2-m3, measured; `GUAARDVARK_RAG_MIN_RERANK_SCORE`
  overrides it), so "what is the capital of Australia?" gets "Canberra". Questions your files
  answer still cite them.
- **Reasoning goes to the Thinking card.** Models that write their reasoning into the answer
  (lfm2.5, granite4.2) have it moved to the Thinking card, a lone `</think>` included. The tag
  pairs (`<think>`, `<thinking>`, `<reason>`, `<reasoning>`, `<thought>`, `<|begin_of_thought|>`)
  are data with per-model overrides, and a quoted tag stays in the text.
- **Model capabilities come from Ollama.** One capability record per model, read from Ollama's
  `/api/show`: an embedding model (bge-m3) is never picked as the chat model, qwen3-embedding is
  not sent `think:false`, and an embedding model's width is read from the model.
- **Web pages are read where the answer is.** fetch_url and analyze_website with a question take
  the passage its rarer words point to. "What does an aardvark eat" on the Wikipedia page opens at
  Feeding instead of the reference list; on 14 questions over five pages the answering sentence
  is in the excerpt for 10, against 5.
- **Photo edits in chat.** An edit, outpaint or likeness request made while the GPU is busy waits
  up to 600 s with a status line (Stop cancels) instead of refusing. The message after a photo is
  sent instead of opening the upload dialog. "Put this person in <place>" keeps a person in the
  scene. The likeness consent card renders on the direct path, tool cards show paths relative to
  the checkout (live and after a reload), and approval cards and in-progress replies use the
  theme's primary colour instead of error red.
- **Video renders start ComfyUI themselves.** Queuing a video from Video Gen, chat or MCP starts
  ComfyUI when it is all the render lacks (`GUAARDVARK_PLUGIN_AUTO_ORCHESTRATOR=0` keeps the old
  error); music videos and the Film Crew still ask for it to be started, and with
  `GUAARDVARK_JOB_SERVICE_START=1` the Film Crew editor starts it too. A finished render's job
  ends complete instead of sitting at 99% and being reported later as stalled.
- **Video limits in data, failures by name, frames checked.** Per-model render limits (canvas,
  frames, steps, guidance, fps, VRAM floor, attention pin) are registry data enforced in one
  place; `GUAARDVARK_VIDEO_STRICT_LIMITS=1` enforces the rest. A request that names no guidance
  renders at the model's own template value instead of 7.5 (LTX 1, Wan 14B 3.5, Wan 5B 5,
  Hunyuan 6, CogVideoX 6); at 7.5 LTX rendered posterised noise. A failed render carries a kind,
  a label and a next step in the status JSON, MCP, the Studio card and the Jobs page, and a
  ComfyUI error names the failing node. Finished clips are checked frame by frame for black
  frames, blown highlights, washed-out colour, wrong size and wrong length, flagged on the card.
- **Video fixes.** CogVideoX T2V and I2V are admitted on a 16 GB card, render after other jobs,
  take a typed negative prompt, and skip the live preview their wrapper crashed. LTX 2.5 snaps to
  the 64 px grid its output lands on. A LoRA at strength 0 loads at 0. A MiniMax H3 render with
  12 or more guides and a user LoRA builds a valid graph. Workflow contract tests check every
  family's graph against a ComfyUI node snapshot in CI, and `scripts/video_smoke.py` renders one
  short clip per installed model.
- **Add new model.** The Hugging Face lookup files each model under its own family (Wan 5B,
  Hunyuan, CogVideoX and repo roots were read as Wan 14B), suggests the 5B for a Wan 2.2 5B LoRA,
  and refuses Mochi and LTX-Video 0.9 by name.
- **Cast Library.** Cast LoRAs are on ComfyUI's LoRA search path, so FLUX and SDXL characters
  render. FLUX characters sample at FLUX's 28 steps and guidance 3.5, and Image Gen locks steps,
  guidance and quality while a character is selected. Image model limits are registry data
  (`GUAARDVARK_IMAGE_STRICT_LIMITS=1` applies the rest).
- **Indexing uses the model chosen in Settings.** Celery workers and scripts embed with the
  Settings embedding model instead of the `.env` one, so switching models and re-indexing takes
  effect.
- **Screen agent.** Every screen task is recorded as an episode (`agent_task_runs`,
  `agent_task_steps`, created at boot; read-only routes under `/api/agent-control/runs`). The model
  sees every step of the task, not the last three. The loop stops when progress stops (four steps
  with no new target and no visible change), with 40 steps and 480 s as the floor instead of a
  fixed 15 and 120 s. "Done" needs a click that changed the screen, a click with no visible change
  is shown as such, and a click limit stated in the task holds. A model that sees but points
  badly borrows a measured eye, and the correction loop clicks its answer for eyes measured to
  judge well.
- **GPU and plugins.** A cancelled batch leaves the GPU wait at once, a crashed plugin reads as
  stopped, and a lease left from before a reboot is released. Orphan cleanup only kills processes
  started from this install, so a second checkout's services are left alone.
  `GUAARDVARK_JOB_SERVICE_START=1` (off by default) lets image, audio and upscale jobs start their
  service too.
- **Dependencies.** jsonschema >= 4.20.

## 2.9.1 — Local-only chat, feedback that teaches, and a start that works offline

- **Chat is local-only again.** The dormant Mistral cloud provider, the `cloud_models_enabled`
  switch behind it and the `/api/llm/*` endpoints are removed. The switch was off by default and
  no page rendered it, but the routes were live and unauthenticated, so an install with
  `MISTRAL_API_KEY` in its environment could be pointed at Mistral by any client that reached the
  API. Local Mistral-family models served by Ollama are unaffected. Hosted models reach Guaardvark
  through the MCP server or the opt-in Uncle Claude escalation, neither of which changes chat routing.
- **`./start.sh` starts offline.** A requirements or lockfile change since the last install no
  longer makes a working environment count as broken: with no route to the package index the
  backend starts on the installed packages, and the frontend keeps its `node_modules` instead of
  letting `npm ci` delete them. The next start with a connection applies the update.
  `GUAARDVARK_OFFLINE=1` forces the offline path.
- **Faster launches when nothing changed.** Python bytecode is cleared and the frontend rebuilt
  only when a fingerprint of the checkout (commit, uncommitted edits, untracked sources, lockfile,
  build-time `VITE_*` env) changed since the last launch; `./start.sh --clean` forces both. The
  clear no longer reaches environments named `venv-*` or `.venv`, so Audio Foundry's music
  environment keeps its library bytecode between launches.
- **Thumbs teach, and can be taken back.** Every assistant reply records its provenance (request
  id, tier, model, persona rule, the memories and retrieval sources its prompt used, the recipe a
  screen task ran, tools). A thumb names its reply by message id; it adjusts the confidence of
  those memories, counts against the recipe, and records corrections and lessons; a second click
  withdraws the verdict and reverses what it taught. The caption under the reply says what it
  taught. Tool cards carry their own thumbs.
- **Any model can drive the screen.** One resolver answers what a model can do by asking Ollama,
  not by matching names (10 of the 23 models on the reference box had at least one detector wrong).
  The user's active model is the brain; when it cannot see, the resolver lends the most accurate
  measured eye. Each eye's axis order is measured on a known board instead of assumed, calibration
  and accuracy live in one store, and eyes are ranked by measured accuracy. A correction loop,
  armed only when the eye's measured accuracy is coarser than the target, re-checks the estimate
  with a marker before clicking. Offline benchmarking, truth-labelled frame capture and a
  calibration page back the measurements.
- **Agent desktop.** Firefox launches on the virtual display with the snap build and its private
  bus; the floating card is square and chat bubbles have a half-opaque background.
- **Dependencies.** beautifulsoup4 4.15.0, Flask-Migrate 4.1.0, mss >= 10.2.0, anthropic >= 1.7.0,
  lucide-react 1.47.0.

- **ComfyUI and the GPU, seven truths.** The plugin's health probe proves the process on :8188 is
  ours (a stranger's ComfyUI on the port used to read as "running" while every Wan batch failed).
  Image-batch bookings release through their generator and a video render books the model's
  VRAM estimate and waits for it before queuing, instead of loading with 1 GB usable and 9.6 GB
  offloaded. The ComfyUI VRAM reserve is declared per model in the registry (MiniMax H3 5.0 GB,
  Wan 2.2 14B 1.0 GB, both measured 2026-09-12); the first render of the other family after a
  launch restarts ComfyUI once with the right reserve, and an explicit
  `GUAARDVARK_COMFYUI_RESERVE_VRAM` still wins. The plugin start re-reads the
  `GUAARDVARK_COMFYUI_*` keys from `.env` every time, so a reserve or attention change needs a
  plugin restart, not a backend restart. A chosen canvas under 1024 on a text-intent prompt is
  kept and batch metadata records the file's real size. A stop/start cycle brings the ComfyUI
  plugin back the way it was. The dead-probe limit is a named constant with its reason.
- **RAG: the index tells the truth.** The unified index manager loads onto the configured pgvector
  store or refuses, never a fresh empty index over the real one. Repository "architectural
  summaries" come only from the model: the old import target was an empty stub, so every summary
  indexed to date was a template; a repository whose model call fails is marked pending, not
  summarised. Purges report a count and a reason; `list_documents` reports an unavailable count
  instead of the page length. The context expander is project-scoped. `read_logs` over MCP scrubs
  machine paths from log lines. (Two audit items were already fixed and are now pinned by tests.)
- **Attachments are answered, not dropped.** A chat attachment over the declared
  `CHAT_ATTACHMENT_MAX_BYTES` (16 MB) gets HTTP 413 or a `chat:error` instead of vanishing at the
  socket buffer; `GET /api/chat/config` reports the limit; the chat page downscales photos before
  sending (longest edge 2048, JPEG 0.9) and shows the size.
- **A self-improvement scan can be cancelled.** `POST /api/self-improvement/scans/<id>/cancel`,
  a `cancelled` status the worker honours at its checkpoints, and a Cancel button that waits for
  it.
- **Building a plugin manager no longer builds a second one.** The status snapshot emitter used
  the process singleton, so any privately constructed manager (a test, a tool) spawned a real-
  registry manager that probed every install port and ran orphan cleanup; one such run under
  pytest took down this checkout's ComfyUI. The emitter now uses the manager that broadcasts, and
  the port-kill path refuses to run under a test.
- **Docs.** HARDWARE.md and INSTALL.md say the same thing about Apple Silicon (stills and LoRA
  training verified; ComfyUI video on Metal has no evidence on file); `--fast` is documented as
  what it gates.
- **Chat asks before it uses a face.** Putting an attached photo's person into a new scene
  (`generate_identity`) now pauses on a consent card: approving records consent next to the photo
  (and under `outputs/consent/` by content hash, so the same image does not ask again), declining
  ends the turn with a refusal and no render. The chat intercepts no longer grant consent on the
  user's behalf, and MCP or CLI callers need a recorded consent for the reference image.
- **Code questions search the code before they read the docs.** When a question mentions the
  source and `search_codebase` is available, the first prompt carries the code tools and holds the
  knowledge-base passages back; they are added, labelled secondary, once a code search has run or
  returned nothing. Other questions are unchanged.
- **The answer says when it was assembled from tool results.** A reply produced after the tool
  budget ran out carries an "Assembled from tool results" chip and its own step row.
- **`guaardvark mcp serve`.** The pip-installed CLI can start the MCP server (stdio, or `--http`)
  from the checkout it finds; with no checkout it says what it looked for. The README's PyPI
  paragraph now says what the package does, the package carries keywords, and the README ends with
  the MCP Registry ownership marker.
- **The identity tool is on by default.** `generate_identity`, its `/identity` command and the PuLID
  pack row no longer wait behind `GUAARDVARK_IDENTITY_TOOL=1`; the consent card and the recorded
  consent are the gate. (Operator-approved 2026-09-19.)
- **Identity renders keep the face again.** PuLID on FLUX had been contributing nothing: the
  pinned node stored its face embedding on the model and deleted it in the node's `__del__`,
  which current ComfyUI fires before the sampler runs, so every render silently ignored the
  reference at any weight. The shipped patch (`plugins/comfyui/custom_nodes.patches/`) moves the
  data onto the cloned patcher's `transformer_options`, where the forward reads it on every step.
  Measured on a synthetic reference (late sixties, white hair, full grey beard): before the fix,
  weights 1.0, 1.5 and 5.0 gave the same clean-shaven man in his thirties; after it, the default
  (fp8, weight 1.0, start 0) renders the reference's hair, beard, age and eyes.
  `generate_with_identity` also takes `weight`, `start_at`, `end_at` and the UNET dtype, and
  `scripts/experiments/pulid_matrix.py` renders a likeness matrix through the product path.
- **Small truths.** The maintenance handler's progress-job cleanup runs the real script instead of
  importing a function that never existed; folder create, upload and document copy answer HTTP 201
  with a message instead of 200 with `"message": 201`; a Setting's repr redacts secret values; a
  chat attachment is served at `/api/outputs/edit_inputs/<name>` so the consent card can show it.
- **The server tells the truth about what it did.** Deleting one image or video batch now removes
  its document, folder and job-history rows and vectors, not just its folder. Starting a service
  plugin whose process died no longer answers "already running": the manager probes the health
  endpoint first and starts it. The Plugins page shows the code-search plugin as running when it
  runs (it answers `/healthz`, not `/health`). `list_documents` over MCP no longer counts RAPTOR
  summary nodes as documents. The progress-job cleanup script that three callers invoked, and the
  health check reported missing, now exists (dry run by default, `--execute` to clean).
- **A chat turn that runs out of tool iterations answers from what it found.** The engine makes one
  more call with tools off and marks the reply `synthesized` instead of emitting an empty response.
- **Credentials stay out of the log.** A failed read or write of a `*_key`, `*_token`, `*_secret` or
  password setting logs the exception type only; SQLAlchemy would otherwise print the bound value.
- **File Manager copies files and folders.** New `POST /api/files/folder/<id>/copy` deep-copies a
  folder into a target (or the root) with `(Copy)` naming; the context-menu actions use it.
- **Settings and Images page say what they do.** Slash commands defined as rules load again (the
  rules endpoint returns a bare array). On Z-Image and Krea 2 Turbo the negative prompt and
  "enhance anatomy" controls are disabled with a note, since those models ignore them, and the
  auto preset's caption says it stuffs quality tags rather than detecting settings. RAG debug shows
  the performance metrics it fetched; LoRA strength saves on blur or Enter; the scan dialog can be
  closed with the scan continuing; the memory merge target is picked from a list, not a prompt.
- **Tests.** `run_tests.py` runs the whole suite by default (4,077 tests) with `--quick` for the old
  filter, and its migration check points at the script that exists. `backend/mcp/tests` collects
  from both the repo root and `backend/`. Twenty-one September test files that had never been run
  now pass; the image generator exposes `get_status()` with the GPU fault the API reports.
- **Web pages are read at the passage the question is about.** `fetch_url` and `analyze_website`
  take an optional `query`; with it, the 2,000-character excerpt is the stretch of the page that
  holds the most of the question's terms (`backend/utils/text_focus.py`) instead of the top of the
  page, which on most sites is the navigation. On the Wikipedia page for the aardvark, "what does
  an aardvark eat" used to return the language menu; it now returns the feeding passage. Without a
  query nothing changes.
- **Chat edits photos: Qwen-Image-Edit, inpaint, outpaint, background removal, and a face
  carried into a new scene.** With a picture attached, chat has `edit_image` (prefers
  Qwen-Image-Edit 2509 FP8 when installed, then FLUX.1 Kontext, then img2img), `inpaint_image`,
  `outpaint_image` (grows the canvas and fills it) and `remove_background` (an alpha cut-out),
  plus `/inpaint`, `/outpaint` and `/removebg`. Plain phrasings route on their own ("remove the
  background", "extend the picture to the left"); "put a hat on this person" stays an edit.
  `generate_identity` (PuLID on FLUX.1-dev: one face photo, a new scene) is built but off by
  default: on the reference 16 GB card it returned a younger, dark-haired man for a grey-bearded
  reference at identity weights 1.0 and 1.5, so it waits behind `GUAARDVARK_IDENTITY_TOOL=1`
  until the likeness is right. Everything they need installs from **Manage Image Models →
  Image editing**: one table declares which pack each tool needs, the modal lists the packs with
  per-row Install and Install all, and a tool without its pack answers one sentence naming that
  modal. Nothing downloads on its own: the PuLID pack now carries the EVA02-CLIP and facexlib
  files its ComfyUI node used to fetch at first use (the plugin patches the pinned node so it
  runs on ComfyUI 0.33; its pack is listed only with the flag), and background removal runs the rembg project's u2net / BiRefNet ONNX
  files through the onnxruntime already shipped, without the rembg package. Measured on a 16 GB
  card: a 20-step Qwen edit in 108 s (ComfyUI keeps 11.2 GB of the FP8 weights resident and
  offloads 8.2 GB), a PuLID render in 28 s, a u2net cut-out in 1 s on CPU; the registry's VRAM
  estimates are those measurements, since the earlier 14 GB guess plus admission headroom
  refused every edit on that card. Model entries: `qwen-image-edit`, `qwen-image-clip`,
  `qwen-image-vae`, `pulid-flux`, `pulid-antelopev2`, `eva02-clip`, `facexlib-face`,
  `bgremove-birefnet`, `bgremove-u2net`. A finished image download is no longer re-announced
  each time the Image Models modal opens after a restart.
- **Add new model is a declared family table, and the server checks the paste.** Which
  architectures a Hugging Face paste can join is now one table (`user_model_families.py`)
  shared by the Image and Video Add dialogs: Z-Image, Krea 2, SDXL, SD 1.5 and FLUX stills for
  images (FLUX UNETs and SDXL/FLUX LoRAs install into ComfyUI), Wan, MiniMax, LTX, Hunyuan and
  CogVideoX for video. A repo the product cannot load (Qwen-Image, SD3, HiDream) is refused by
  name instead of being filed under SDXL. Look-up reads the license, gated state, pipeline tag
  and `model_index.json` class; `hf.co` and `refs/pr/N` revisions parse; dataset and Space
  URLs are refused. Registering re-inspects the repo on the server (the client's
  `has_model_index` and file list are no longer trusted, and a file path cannot leave the
  repo), the same repo and files twice answers 409 with the existing id, and a catalog add
  succeeds even when the Install could not start. Image installs gained the video downloader's
  behavior: persisted status, stall detection that keeps its lock, progress from the real
  destination folder, already-installed short-circuit. The dialogs share one look-up hook,
  clear a stale preview when the paste changes, use a radio for a single file, offer a filter
  for long file lists, show name, family, size and license before Install, and can add without
  installing. Remove asks whether to delete the files on both modals; Batch Image has Manage
  models.
- **Audio Studio has a Manage models modal, and Generate never downloads weights.** Audio
  Studio's first Generate used to fetch weights from Hugging Face on its own (ACE-Step 8 GB,
  the gated Stable Audio Open). Weights now install only from Audio Studio → Manage models
  (voice, music, FX rows with sizes, per-row Install and Install all missing; the plugin can be
  started from there), listed and downloaded by the backend so the modal works with the sidecar
  stopped. The loaders refuse a cache miss and name the modal instead of downloading.
  Installs fetch only the files the loaders read: Chatterbox is five files (3.3 GB) out of a
  13.9 GB repo, Stable Audio Open skips its duplicate root checkpoints (5.3 GB of 15.7). MiniMax
  Music 3 keeps installing into ComfyUI through the same button. Routes:
  `GET /api/audio-foundry/models`, `POST .../models/download`, `GET .../models/download-status`.

## 2.9.0 — Agent skills, a Claude Code plugin, and MiniMax H3 at its ceiling

229 commits since 2.8.1. A coding agent can drive Guaardvark through fifteen Agent Skills, a
Claude Code plugin installable from this repository, and an MCP server that behaves the way its
tools are described. MiniMax H3 is wired through the product, users can add their own Hugging
Face models, and the Settings page, chat defaults and retrieval were rebuilt or fixed.
**No database migration.** Python and frontend dependencies changed; the next `./start.sh` sees
the edited requirement files and reinstalls, and the frontend installs from its lockfile.
Interconnector clients: Update Now, restart, and rebuild the frontend bundle.

- **Wan 2.2 14B no longer renders black rectangles under ComfyUI's ck attention.** ComfyUI's ck
  (Comfy Kitchen INT8) attention left NaN patch tokens in Wan 2.2 14B image-to-video latents,
  which decode as black rectangles: 6 of 9 Lightning renders at 960x544 with the same seed. The
  same graphs with PyTorch attention had no NaN. The Wan 14B registry entries now declare
  `attention: "pytorch"`, and the graph adds a `ModelAttentionBackend` after the LoRAs when
  `GUAARDVARK_COMFYUI_ATTENTION` asks for ck, sage or auto and ComfyUI offers the node; a default
  launch builds the same graph as before. MiniMax H3, where ck was measured faster with identical
  frames, keeps it. A failed `/object_info` fetch is no longer cached, so a ComfyUI stopped for
  another GPU job no longer reads as every node missing until the backend restarts.
- **Adjust & Retry keeps the speed profile; a profile's LoRAs are not free adapters.** A batch
  saved its step count but not its speed profile, so reloading a 4-step Lightning batch came back
  as Standard at 4 steps, and the reload counted those steps as typed, which bypassed Wan's
  20-step floor. Batches now save `speed_profile` and `style_embedding`, and the reload keeps the
  stored steps only when `steps_explicit` says a person typed them. The Video Gen page no longer
  lists a speed profile's LoRAs as adapters, and the backend refuses them with a message naming
  the profile (`speed_profile_loras` in the registry). Tests: `backend/tests/services/test_wan_speed_profiles.py`.
- **MCP tools that need the backend reach it over HTTP.** The MCP server has no Flask app, so any
  tool that touched `db.session`, `current_app` or `flask.request` failed with "Working outside of
  application context". Those tools now hand their work to the running backend
  (`backend/utils/backend_http.py`, `POST /api/tools/execute`, two new GET routes for the
  repository map and dependency graph); Film Crew, music video, bulk CSV, video and animation run
  in the backend process, and `backend.app` refuses to import inside the MCP server.
- **The MCP adapter behaves the way its tools are described.** Guard state is per client session;
  an identical call is refused only while the first is still running, and a tool that keeps
  failing pauses for 60 s instead of staying blocked. Every tool declares read-only (and
  destructive where it can discard something), published schemas carry defaults, enums and
  bounds and arguments are validated before a tool runs, a state-changing call accepts an
  `idempotency_key`, `resources/list` pages with a cursor, the `/outputs/<path>` download route
  registers again, and `doctor --call` makes one real read-only call per tool family.
- **Verbatim prompts shows what the server saved.** The Settings toggle flipped before the save
  and swallowed a failure; it now disables itself while saving, takes `enabled` and
  `forced_by_env` from the response, and reports a failed save.
- **Bring your own Hugging Face models.** Manage Video Models adds a model, LoRA or text encoder
  from a pasted Hugging Face URL, a text encoder can be picked per generation, and user LoRAs and
  encoders work on LTX and Hunyuan as well as Wan and MiniMax. The Images page adds Hugging Face
  image models and LoRAs the same way.
- **Settings.** The page was rebuilt around what each control does, five settings that reported
  the wrong state were fixed, the Rules page filters learned rules, each retrieval profile has an
  editor, and the Workspaces navigation choice writes the value the layout checks for.
- **Ollama.** Only what `start.sh` started is stopped (`--keep-ollama`, `--all`,
  `--external-ollama`, with matching Settings switches), and every request carries a context size
  instead of inheriting the chat model's Modelfile window.
- **Chat.** A host can hand the engine its conversation and hooks, so an embedded assistant runs
  the engine's tool loop; Floating Chat messages have a copy-text icon.
- **Video fixes.** The H3 Turbo 4-step profile no longer refuses the default canvas, the
  effective-settings chip names the model that will run, the end-frame control says what it does,
  and a failed task shows its reason instead of sitting at 0 %.
- **macOS.** AppleDouble sidecar files are stripped, the LoRA venv is created, the backend
  defaults to port 5055 away from AirPlay Receiver, pgvector builds from source when Homebrew's
  formula skips the running Postgres major, and Stable Audio Open may try Apple Silicon when
  opted in.
- **Interconnector.** `frontend/public`, `VERSION` and `celery_beat_gates.py` now reach clients,
  with the allowlist guard running in CI.
- **Dependencies.** OpenCV is locked to 4.11.0.86 across its three distributions (the last line
  that accepts numpy 1.x; numpy stays on 1.x) and the unused CV stack is gone; Vite 8, Vitest 5,
  react-grid-layout 2 and zustand 5 on the frontend; `mcp>=2.1.1`, `peft>=0.20.0`,
  `llama-index-vector-stores-postgres>=0.9.0` and `numba` in the backend.

- **MCP calls no longer hang on a busy GPU, and the MCP server no longer renders.** The MCP server is its own process, and `generate_image` used to load a diffusion pipeline inside it, next to the backend's; a failed result then reached the client as `(no output)` because the adapter dropped `ToolResult.error`. Now the adapter tags calls with `transport=mcp`, and `generate_image` in that context hands the prompt to the backend over its HTTP API (queued by default, returning the batch id in ~10 ms; `wait_for_result=true` polls the backend and returns the file), `get_generation_status` reads any image or video batch back with file URLs (idempotent, so polling is not blocked by the duplicate-call guard), and failed results carry their error text. Inside the backend (chat) the inline render is unchanged. The MCP adapter now runs every tool on a worker thread under the configured timeout (default raised from a never-enforced 30 s to an enforced 120 s; 30 min for a call that asked to wait), answers a timeout with a message that the work is still running, and per-tool argument defaults live in `data/config/mcp.json` `server.tools.argument_defaults`. Tests: `backend/mcp/tests/test_smoke.py`, `backend/tests/unit/test_image_tool_queue.py`.
- **AGENT_GUIDE.md.** The operating contract for a coding agent that uses Guaardvark: first-interaction rules, Rule Zero (every job goes through a skill), a mandatory preflight that turns the hardware tier into what this box can do, the announce-before-spend / ask-before-switch / no-silent-downgrade contract, the human checkpoints with the route that releases each, how the tools behave over MCP, prompting rules per model family, a quick lookup, what not to do, and a contributor section. `AGENTS.md` becomes the router that points at it.
- **Claude Code plugin + marketplace.** `.claude-plugin/plugin.json` and `marketplace.json` make the repository installable with `/plugin marketplace add guaardvark/guaardvark` and `/plugin install guaardvark@guaardvark`: the skills load as `/guaardvark:<skill>` and the MCP server starts from the checkout path the install asks for.
- **Agent skills pack.** `.agents/skills/` carries fifteen Agent Skills (`setup`, `-image`, `-video`, `-music-video`, `-film-crew`, `-voice`, `-music`, `-upscale`, `-cast`, `-models`, `-swarm`, `-knowledge`, `-code`, `-outreach`, `-ops`), each naming the exact MCP tool or REST route for its flow, so a coding agent (Claude Code, Cursor, Codex, OpenClaw) can drive a running Guaardvark without guessing endpoints. `python -m backend.mcp install --skills` links them into `~/.claude/skills`; the pack README is `.agents/skills/README.md`.
- **Z-Image gets prompts as prose, never as SD-era tags.** A plain sentence such as
  "a man and woman watching a movie on a couch, her head on his shoulder" was leaving the
  Images page with 22 phrases appended ("full body shot, realistic stance, correct anatomy,
  anatomically correct, ..."), boilerplate written for CLIP-captioned SD 1.5. Z-Image's
  encoder is an LLM and reads those as scene content: on this box the stuffed prompt gave
  posed, camera-facing figures with tangled legs on four of four seeds, while the bare
  sentence or a prose rewrite on the same seeds was clean. The 1,400-character anatomy
  negative was never reaching the model at all (CFG-distilled, guidance 0). Each stills
  family now declares a `prompt_style` in `backend/services/stills_defaults.py`; for
  "natural" families the offline enhancer sends the sentence as written (plus one prose
  clause for a non-photo style), and the default enhance rung becomes the media director's
  new prose contract, a port of the prompt-enhancer template the model's authors ship with
  their demo, which falls back to the exact sentence when no chat model answers. Chat and
  batch share the change; the Images page's prompt preview now resolves "auto" to the
  default model so it shows the policy that actually runs. Krea 2 keeps tags until it is
  measured the same way.
- **The Director asks the active chat model first.** Every Director call (stills rewrite,
  storyboards, edit refinement, video and music video planning) was hard-wired to
  `gemma4:e4b`, then any gemma, then whatever was installed, ignoring the model made active
  on the Settings page. The ladder is now: an explicit per-job model, then the Settings-page
  model, then any installed gemma, then any installed qwen, then the rest, matched anywhere
  in the tag so a custom build such as `someone/Gemma-4-custom` counts. Embedding models
  never qualify. The stills rewrite tries up to three rungs, so a model that errors or hands
  back the wrong number of prompts is skipped rather than silently dropping to the raw
  sentence.
- **The chat can search the code.** `search_codebase` is one tool name for "search this
  project's source": by meaning or by symbol, returning files, line numbers and the code. With
  the new zvec-grep plugin (`plugins/zvec_grep`, off by default, Node 22, CPU, everything on
  the machine) it runs a local vector-plus-keyword index of the checkout; without it, the
  repository's regex search. Questions about the source keep the tool in the prompt and get
  one system line saying the code is already indexed. Measured 2026-09-08 on eight questions
  about this repository with document retrieval off: baseline made no tool calls and
  answered three with hedges; with the tool every question called it and seven came back
  naming the right file and function. Four engine fixes came out of the trial and apply to
  every tool: the result a tool hands back to the model is capped by a budget the tool
  declares (`BaseTool.observation_chars`) instead of a flat 500 characters that left a search
  with a header and no code; a tool call written in signature form
  (`search_codebase(query:string='x')`) is normalised instead of failing as an unknown tool;
  an MCP server's error result is a failure, not output; and the request's `project_root`
  reaches tools that need it. Known: with document retrieval on, the model still prefers the
  documents and rarely reaches for the tool.
- **Thinking is off unless someone asks for it, everywhere the product talks to Ollama.**
  The Chat page's "Chat thinking" setting was documented as off by default while the stored
  value said on, so every reply on this box and on a client's box paid for gemma4's hidden reasoning:
  the same question measured at 1,163 generated tokens and about 40 s for a 554-character
  answer with thinking on, 183 tokens and about 10 s for an 858-character answer with it off.
  Outside the Chat page nothing set the flag at all, and a thinking model given a token cap
  can spend the whole cap reasoning and hand back an empty answer (the agent's narration
  fallback, an 800-token call, did exactly that). One predicate now decides which models
  reason, `model_supports_thinking` in `backend/utils/ollama_resource_manager.py`, by name
  pattern and then by Ollama's own capabilities list, so qwen3 is covered and a family the
  list has not met is still caught. `build_ollama` turns thinking off for those models unless
  the caller passes `thinking` itself; `get_llm_instance(model=...)` accepts `thinking`,
  `request_timeout`, `json_mode`, `num_ctx` and `num_predict` like a white-label build already
  did; the model-switch and startup instances, the brain's capability probe, the diagnostics
  ping and the agent's narration fallback all go through the same helper. The Chat page's
  per-chat `/thinking on` still wins, and the retry after an Ollama serializer crash now keeps
  that choice instead of silently reasoning again. Retrieved context handed to the chat model
  is cut on whitespace (`backend/utils/text_cut.py`): a 500-character slice through "4:12"
  left "4:1" in a prompt and the model repeated it as fact.
- **The same answer-only default for every direct Ollama call.** The film crew's
  screenwriting and consensus calls, the character generator, the video, media and music video
  directors, the animation steering prompt, the video quality review, the H3 prompt polish, the
  outreach persona and grader, the natural-language control plane, the lesson distiller, image
  OCR and the music prompt rewriter each built their own request without a `think` field, so a
  thinking model could spend a 150- or 400-token cap on reasoning and return nothing to parse.
  Every one of them now spreads `think_payload(model)`, which is `{"think": false}` for a model
  that reasons and nothing for any other.
- **Three chat defects seen on camera 2026-09-05.** A thinking model is prompted with
  `[tool_call]` markup, but the stream only held back the angle-bracket form, so the raw
  markup typed into the bubble for a second before the parser consumed it; both forms are
  held back now, and neither reaches saved history. A reply that echoed the tool list
  (`search_knowledge_base(query:string, top_k:int?)...`) was non-empty, so the empty-answer
  retry never fired and the echo became the answer; the turn is now repeated once with
  thinking off and says plainly if the model echoes again. On the legacy agent-loop and
  file-generation paths the page appended a second user bubble after the optimistic one and
  read a `final_answer` that `tool_result` and `file_generation` replies never carry, so a
  finished CSV was reported as "Agent execution completed with no response"; the bubble is
  reused and the server now returns the `display_content` it already persisted.
- **Chat retrieval had been failing on every turn.** The hybrid retriever ran its vector and
  keyword legs through a nested event loop; inside a request thread the first call died with
  "Detected nested async" and every later one with asyncpg's "another operation is in
  progress", so the model answered from memory and told people nothing was indexed while 18
  documents were. The two legs now run in sequence on the store's synchronous engine
  (`use_async=False` in `backend/services/indexing_service.py`); a question about the indexed
  README comes back citing it.
- **One active video model for every pipeline.** Chat `/video`, `videos generate` in the CLI,
  batch requests that omit a model, the music video and Film Crew all pick their model through
  one resolver: an explicit id, else a per-pipeline override, else the global setting at
  `/api/settings/active_video_model`, else the largest installed model the card can hold. An id
  that cannot run is refused in one sentence; families are never swapped silently. Omitted fps,
  frames, steps and canvas fill from the model's declared native values, so the CogVideoX
  low-VRAM path no longer cuts steps below the model's floor. Note: where the music video and
  Film Crew editor used to hard-code Wan 2.2 14B I2V, the default now follows the registry,
  which has been Wan 2.2 5B TI2V since July; pick 14B in the picker or the setting to keep it.
- **Music video and Film Crew start from chat, the CLI and MCP.** "Make a music video from
  song.mp3, neon noir" and "film this script …" create the project and start analysis or the
  screenwriter, then stop at the Studio gate: nothing is approved and no GPU render starts
  outside Studio. A song path or script path given to those tools must sit under the uploads or
  outputs directory or the install root. Frame counts snap to each model's declared grid,
  MiniMax's 17k+5 included.
- **Paths from a request stay inside the directory they belong to.** One helper,
  `backend/utils/path_guard.py`, joins caller-supplied names under a server-chosen root and
  refuses anything that lands outside it; forty call sites (batch video, files, backups,
  outputs, jobs, uploads, the interconnector, the swarm and video-editor sidecars) now go
  through it instead of their own `resolve()`/`startswith` checks. Vector-store table names
  are quoted through psycopg2's `Identifier`, the self-test category is allow-listed before
  it reaches a subprocess, Audio Foundry proxy replies are always JSON, and the system map
  and `/build` accept roots inside the running codebase or the uploads directory only.
  Closes the 280 open code-scanning alerts except the 21 that describe operator-directed
  browsing of the server's own filesystem, which are dismissed with reasons.
- **GPU faults are reported as GPU faults.** A CUDA error that kills the context (launch
  timeout, illegal memory access, device-side assert, uncorrectable ECC and kin) is now
  recognised in one place. The backend records it, refuses further GPU work immediately
  instead of retrying it, fails the rest of a running batch without trying each prompt, and
  tells the user the backend needs a restart. Before this, one driver watchdog reset left
  every later image request failing for hours with "pipeline failed to load — usually VRAM
  pressure or an incomplete download". Status reports the fault under `gpu_fault`.

- **Capability contract.** Every video model entry can declare modes (text, first frame,
  last frame, first+last, reference), audio in and out, whether it samples with CFG, its
  frame rule and rate, clip bounds, a step floor and default, speed profiles, style
  embeddings, reference limits, per-VRAM-class starting settings and its license.
  `model_capabilities()` fills family defaults for older entries; `/api/batch-video/models`
  exposes the record; the Video Generator, `generate_video`, Film Crew and the music video
  pipeline read it instead of testing a family name. The step floor now lives in the
  registry, so API and MCP callers get it too; a value a person typed still wins.
- **MiniMax H3.** Reference build, unpruned Int8 (24GB) and BF16 (48GB) rungs, the three
  turbo LoRAs as optional companions behind speed profiles, ten style embeddings, all six
  aspect ratios, last-frame and first+last-frame modes, image and audio anchors at any
  frame, and the reference graph (9 images, 3 clips, 3 audio files) with references named
  in the prompt in wiring order. A prompt compiler renders Guaardvark's structured intent
  into the model's format (numbered shots with cut times that add up to the clip, speaker
  ids, tagged dialogue in the model card's eleven languages), with an optional polish pass
  by the local director model that is discarded if it touches the dialogue. Eight authored
  prompt presets ship in `plugins/comfyui/scripts/prompt_bundles/minimax_h3`.
- **Film Crew on H3.** A production can name its video model; on a native-audio model each
  scene renders as windows of at most fifteen seconds with the cast's lines spoken by the
  model, joined on the storyboard stills, no voiceover laid over them, the score mixed
  under the window's own soundtrack. Cast reference images go in as references when the
  reference build is installed.
- **Music video on H3.** The clip profile (rate, frame bounds, native audio) comes from the
  registry; on a native-audio model each cut renders in one pass with the song slice
  anchored at frame 0 so the motion follows its beats, the song staying the master track.
- **Chat and MCP.** `generate_video` takes model, aspect ratio, seconds, first and last
  image, references, audio and a speed profile, each checked against the model's record;
  the assistant is told the H3 prompt format on video pages. Publishing adds a
  "Generated with MiniMax H3 on Guaardvark" line to posts that carry H3 clips (opt-out per
  connection) and enforces a per-platform clip-length cap declared in data.
- **ComfyUI launch.** `GUAARDVARK_COMFYUI_ATTENTION=auto|ck|sage|pytorch` selects an
  attention backend (Comfy Kitchen int8 ships in the venv; SageAttention is never
  installed for you); `GUAARDVARK_COMFYUI_RESERVE_VRAM` raises the reserve a partially
  loaded model needs. The plugin restart route no longer fails on a missing attribute.
- **Measured** on a 16 GB RTX 40-series card with 64 GB-class RAM, pruned Int8, 864x480, 124
  frames (5 s), 20 steps, PyTorch attention: 6.5 minutes wall, about 17 s per step, VRAM
  peak 14.5 GB with most of the transformer offloaded, ComfyUI resident memory peak 27 GB;
  the clip was clean. The first attempt ran out of memory at 1 GB of reserve; 3 GB
  finished. Same seed and canvas: the 8-step turbo profile 186 s with the subject,
  motion and background intact and slightly softer fur (now the 16 GB starting
  profile); Comfy Kitchen int8 attention 339 s at 15 s per step with frames
  indistinguishable from PyTorch (opt-in until the other families are compared). On the
  turbo profile the 10 s clip took 237 s and the 15 s clip 372 s, both coherent to the
  end at 480p; those tiers now appear as duration presets. The 1344x768 canvas ran out
  of memory at a 3 GB reserve and rendered at 5 GB (`GUAARDVARK_COMFYUI_RESERVE_VRAM=5.0`):
  171 s on the 4-step 768p profile with the transformer fully offloaded. An audio anchor works as a
  performance track: a 4 s narration anchored at frame 0 came back in the clip's
  soundtrack with a 0.91 waveform correlation (0.99 on the envelope), rendered in 138 s
  on the turbo profile.

### CLI

The `guaardvark` command is now a peer of the web UI, not a subset.

- **One command catalog.** Slash router, tab completion, `/help`, and the contract tests
  share `COMMAND_TREE`. `/imagine`, `/video`, `/voice`, `/ingest`, `/agent`, `/web`,
  `/load`, `/skills`, and `recipes` complete. Unknown commands get “Did you mean…?”.
  Completion works without a leading `/`.
- **Theme-true prompt.** REPL colors follow `/theme` (including `day` and `auto`). Compact
  banner on short terminals so the 30-row aardvark art does not overflow. Chat prefix is
  the brand mark, not a llama. `/clear` uses Rich. Config lives in `~/.guaardvark/cli.json`
  (legacy `~/.llx` still read). `/web` uses the real frontend port from runtime.json.
- **Studio commands.** `plugins`, `gpu`, `mcp`, `audio`, `swarm`, `lessons` wrap the
  existing APIs. `guaardvark completion bash|zsh|fish` prints a shell script.
  `guaardvark doctor --cli` reports terminal graphics / tmux passthrough.
- **Show the artifact.** `/imagine` previews inline (Kitty / iTerm / chafa). `/voice`
  plays locally. `/agent shot` dumps the agent desktop. Jobs notify on complete.

## 2.8.1 — Profiles, extensions, and a bootstrap that converges offline

16 commits since 2.8.0. Two product-shaping features — a profile switch and a client
extension seam — and a set of installer fixes from watching a client box with a flapping
resolver fail to finish bootstrap for an evening. Nothing in this release changes the
database or the knowledge index; upgrading is a pull and a restart.

- `start_postgres.sh` takes the role, database, host and port from `DATABASE_URL` and never
  re-provisions a role it did not create; before this a fork with its own role on the same
  machine had its password reset and its URL rewritten to the stock database. `start.sh` and
  the agent display kill only a port's listener, not a process holding a client socket to it.
  The DSN is logged with its password masked. ComfyUI's liveness probe tolerates ~2 minutes of
  silence while a 20 GB+ model loads on a 16 GB card (measured downstream), instead of 20 s.
- **Profiles.** One switch sets the product shape: `GUAARDVARK_PROFILE=<name>` in `.env` or
  `./start.sh --profile <name>`. `workstation` is today's product and sets nothing;
  `creator` is the media workflow (image, video, audio, Film Crew, LoRA, upscaling) with the
  agent, knowledge-index, outreach and automation subsystems left installed but unlisted and
  off by default; an extension can ship its own. An explicit `.env` value, flag, plugin toggle
  or DB setting always wins over a profile, and hidden means unlisted, never removed. See
  `backend/profiles/README.md`. The sidebar lists what the profile lists, `/` lands where it
  says, Settings → Product Profile switches profiles (applies on restart), and a fresh
  install asks once — Creator or Workstation — before anything else.
- **Extensions.** A client vertical lives in `extensions/<id>/` — blueprints, models, Celery
  tasks, column migrations, seeds, a profile, an optional sidecar plugin — and core loads it
  through fixed hook points without any core file naming it. A broken extension is reported
  by id while the others still load, and a declared URL prefix with no mounted route is an
  error rather than a silent 404. Extensions register handlers for their own task types
  instead of editing the unified task executor. `extensions/_template/` is the starting point;
  see `extensions/README.md`. On the frontend, `extensions/<id>/frontend/index.jsx` contributes
  routes, nav groups, themes, page context, chat surfaces, store state, a header bar and a
  logo; core merges them at build time and imports for the extension resolve through core's
  dependencies and the `@` alias.
- Settings → Maintenance gains **Delete History**, next to Clear Cache: removes every
  batch-image, batch-video and audio generation — the media directories and files, their
  `documents`/`folders` rows and `job_history` entries — and logs each purge to
  `retention_audit`. Batches still generating are skipped. Film Crew productions, video
  editor projects, the cast library and LoRAs, and chat history are not touched. The audio
  sidecar gains `DELETE /jobs` so its in-memory job list and its `.jobs` files stay in step.
- **Bootstrap converges offline.** Every step that contacted a package index even when
  nothing needed to change is gone or gated: `install_pytorch.sh` probes the venv first
  and skips the 3 GB torch re-stage when the exact build is already installed
  (`GUAARDVARK_TORCH_FORCE=1` restores always-reinstall); the torch channel comes from the
  hardware policy instead of a second table that disagreed with it (cu121 vs cu124 on
  Ampere/Ada made the reconciler and `start.sh` swap the CUDA stack back and forth); the
  numpy/setuptools re-pin probes offline (`scripts/lib/venv_pins.sh`) and only reinstalls
  a violated spec; the cli reconciler skips when the editable install already points at
  `cli/`; and `system-manager` never creates a venv from a non-3.12 interpreter (Ubuntu
  26.04's `python3` is 3.14, whose venv compiled numpy from source and failed).
- Every bootstrap pip pass runs under `backend/constraints.txt` (`PIP_CONSTRAINT`, operator
  value wins), which now caps `opencv-contrib-python`, `tifffile` and `ml-dtypes` at their
  last numpy<2 lines. Before this the unconstrained CV pass upgraded numpy to 2.x on every
  boot and the torch pass dragged it back, looping through a full torch re-stage each time.
- The CV / face-restoration stack (gfpgan, realesrgan, basicsr, facexlib, controlnet-aux,
  mediapipe — hundreds of MB) is opt-in with `GUAARDVARK_INSTALL_CV=1` instead of
  installing on every GPU box. Both consumers import lazily and degrade when it is absent.
- Two installs on one machine no longer see each other's Celery workers: `start_celery.sh`
  and `start.sh` count a worker only when its working directory is under this checkout,
  the same confinement `stop.sh` already applies. The pgvector step distinguishes a
  missing package from a missing superuser, names the package for the major actually
  serving, and reads the same configured URL as the role and database do.
- **Interconnector sync ships every `backend/` package.** The sync allowlist named
  `backend/` packages one by one, so `backend/profiles` and `backend/extensions` never
  reached a client while the synced `config.py` / `app.py` already imported them — every
  client boot after Update Now died with `cannot import name 'extensions' from 'backend'`.
  The nine missing entries are listed and a test walks the real `backend/` directory so
  the next new package fails in CI, not on a client.
- The PyPI project page shows the README again. `setup.py` read `long_description` from the
  repo root, which the wheel build cannot see; the 2.8.0 wheel published with an empty
  page. The release build now copies `README.md` into `cli/` the way it already does
  `VERSION`.

## 2.8.0 — MiniMax H3, a rebuilt knowledge index, and a cleaner clean install

367 commits since 2.7.0. The largest single change is the knowledge index, which was
rebuilt from the storage layout up and needs one re-index (see the note below). Around
it: three new video model families, an overnight self-improvement director, Discord
through the same chat engine as the UI, a privacy audit of every path that could reach
the network, a platform layer with macOS in CI, and the clean-install bugs a tester
found on a fresh Windows 11 / WSL2 box.

**This release requires a full re-index of your knowledge base.** Existing vectors were
built with different chunking and are not migrated. Nothing is lost — your documents are
the source of truth and are re-read from disk — but plan for the corpus to be
unavailable while it rebuilds. See *Upgrading the knowledge index* below.

### Clean-install fixes

All three were reported against a fresh install on 2026-08-29 and all three were real:

- **Film Crew failed with `model 'gemma4:e4b' not found`.** The installer's hardware
  policy pulls `gemma4:e2b` on most machines; the swarm agents hard-coded `e4b`. A chat
  model name is now a preference resolved against what Ollama actually has — same
  family first, then the saved active model, then the policy's tier model
  (`backend/services/ollama_chat_model.py`).
- **pgvector was never installed.** `start_postgres.sh` provisioned PostgreSQL but not
  the `vector` extension the index stores into, and enabling it needs a superuser the
  app role is not. Provisioning now installs `postgresql-<major>-pgvector` (Homebrew
  `pgvector` on macOS) and runs `CREATE EXTENSION`; existing installs get it on the next
  start, with one sudo prompt.
- **LoRA training stopped at `No module named 'peft'`.** Z-Image training runs in the
  backend venv, which never listed it. It does now.

### Video generation

- **MiniMax H3** — download plan in the video model registry and generation through
  ComfyUI. It fits a 16 GB card at the template's settings; see *Known limitations*
  for the speed caveat.
- **LTX-2.5 distilled** as a local ComfyUI family, with I2V/T2V aligned to the official
  pipeline for identity preservation, a preflight file check, and the audio VAE
  registered where the loader actually looks.
- **HunyuanVideo 13B** T2V/I2V (GGUF Q5_K_M) in the downloader and generator.
- **Wan 2.2** — quality presets can no longer hand Wan a step count it cannot render
  (`minSteps` on the model entry, measured against the smearing that 10 steps produced);
  the 14B's trained sampler shift is fixed at 8.0 by default instead of scaled by pixel
  area; 1:1 is back; a sampler profile toggle for the 5B (adaptive euler or official
  uni_pc); 24 fps presets and a Motion preset that reaches the model; guidance comes
  from the model's own workflow.
- **Live latent preview** while ComfyUI renders.
- Long renders survive: VRAM-wait admission, staged progress, a real start budget for
  the ComfyUI launcher with a loud fallback, and a ComfyUI interrupt scoped to the
  prompts we queued rather than everything in its queue.
- A per-family pixel-area clamp prevents hangs; an unsupported aspect ratio is clamped
  server-side as well as in the UI.
- The chosen model animates its own keyframe; a failed director pass no longer switches
  the prompt enhancer off.
- Video from inline chat (`generate_video` tool), a fullscreen player with prev/next,
  and a VLM temporal-quality reviewer (MiniCPM-V 4.5).

### Images and the media workspace

- One tabbed media workspace, a route per tab.
- **Image upscaling**, single and batch.
- Batch images: clear completed batches from the queue, Adjust & Retry no longer
  multiplies the prompt by the quantity, prompt auto-detect no longer silently
  overrides steps (and has a toggle), Z-Image keeps its CFG-free defaults.
- The hidden SD-1.5 fallback is gone; img2img goes through the same guards as txt2img;
  large canvases no longer take the desktop down with them; the seed generator builds
  on CPU when CUDA cannot initialise.
- Documents: opt-in media gallery, fast streaming PDF viewing and an in-app DOCX viewer.

### Knowledge index

Vectors moved to pgvector, hybrid search is back, and ingest is roughly an order of
magnitude faster. Measured on the same machine and the same model, ingesting the same
corpus:

Measured on the same machine and the same model, ingesting the same corpus:

| | before | after |
|---|---|---|
| Fixed cost per document | ~3.5 s | **0.02–0.07 s** |
| Characters embedded per chunk | ~2,230 | **~800** |
| A 151 KB document | 19.3 s | **6.1 s** |
| A 2 KB note | 9.3 s | **0.1 s** |

Four things account for most of it:

- **Every chunk was being embedded twice.** The text kept for citations was stored in
  metadata, and metadata is concatenated ahead of the chunk before embedding — so each
  chunk was sent to the model as both its text and its own metadata. Roughly half of all
  embedding work was duplication.
- **Chunks are sized by what is embedded**, not by what they carry. Chunk size is
  computed as `size - len(metadata)`, and that metadata is now excluded before splitting
  rather than after, so a document with a long path and tags no longer loses most of its
  chunk to text it was never going to embed.
- **The index no longer rewrites itself on every document.** It kept a JSON copy of every
  node and rewrote the whole file each time a document was added, so adding one document
  got slower as the corpus grew. That file is gone.
- **Garbage collection is amortised** rather than run twice per document. In a process
  holding the ML stack a full collection costs ~250 ms, which on a small file exceeded
  parsing, chunking and embedding combined.

Ingest cost is now flat in corpus size: one constant pair of coefficients predicts it
across a corpus growing from 0 to 703 documents and 36,000 chunks.

#### Keyword search moved into PostgreSQL

The keyword half of hybrid search now queries the full-text index PostgreSQL was already
maintaining, instead of an in-memory index rebuilt from a JSON file. Retrieval behavior
is unchanged in shape — same fusion, same adaptive weighting, same reranking — but it no
longer depends on a file that had to be rewritten constantly, and it can filter by project
in SQL rather than after the fact.

Ranking is tuned for how people actually search. Rare words now decide a query: asking for
a specific name, identifier or error code puts the passage containing it first, instead of
letting common words in the rest of the question outvote it.

#### Also fixed in the index

- **Client, project and job metadata was never indexed.** Both metadata indexers passed
  their metadata in a form the indexing layer rejects, so every attempt failed and logged a
  message that read like a transient problem. They now work.
- **Uploads went through a lesser pipeline than everything else.** Files uploaded through
  the UI were read as plain text — a PDF or DOCX arrived as mojibake, markdown was never
  sectioned, and re-indexing appended a second copy instead of replacing the first.
- **Re-indexing generated text left the old copy behind.** A repository summary, client
  profile or extracted relationship stayed in the index after being regenerated, competing
  with the current version at query time.
- Re-indexing a document is no longer slower on a large corpus than a small one.
- Documents with no headings no longer explode into tens of thousands of fragments.
- Audio and video files are no longer fed to a text reader. They are not yet indexed;
  they are simply left alone until transcription lands.

- Deleting a document now actually removes it from the knowledge base; documents left
  PENDING by an interrupted run are requeued; auto-resume defers to an Ollama outage
  instead of condemning documents to it.
- Corpus sensemaking and a document navigation surface; index profiles (one registry,
  several derived projections); a staged document archive with filter, dedup and
  chronology; a `docling` dependency declared so PDF and Word files can be indexed at all.
- The knowledge tools work inside the MCP subprocess.

#### Upgrading the knowledge index

1. Back up if you want a fallback: `pg_dump` your database, and keep `data/docstore.json`
   until you are satisfied.
2. Upgrade and restart.
3. Re-index. The knowledge base rebuilds from your documents; the background catch-up job
   will work through them on its own, or drive it directly for a bulk rebuild.
4. `data/docstore.json` and `data/index_store.json` are no longer used and can be deleted
   once the rebuild finishes.

If you run PostgreSQL with default memory settings, `scripts/tune_postgres_for_rag.sh`
raises the two that matter for a vector index of any size. It prints what it would change
with `--dry-run` and needs root only to apply.

### Chat

- The floating chat keeps its thread across a refresh and names the page it is
  looking at; a distribution can declare which pages are chat surfaces.
- Pluggable per-turn context providers, and a knowledge-source registry on the RAG
  retrieval step; facts supplied by a provider are not treated as a web-search question.
- Markdown tables render as tables; a pasted description no longer triggers image
  generation; explicit "remember this" intents are captured.
- Rule bundles apply by name (`flask load-rules`), and Guaardvark ships its own voice as
  one; lesson bundles load into agent memories.
- The Ollama context window is bounded on every call that was leaving it unset.
- `list_documents` joins the core tools.

### Self-improvement and autoresearch

- Autoresearch rebuilt as a research system: live parameters, honest evals, bounded
  overnight runs with two-fidelity evaluation, a real kill switch.
- One overnight director schedules retrieval tuning, code tuning and Auto Improve.
- Proposals and research runs bind to the saved active model in the worker; a directed
  run only counts as a success when it staged a fix; bulk approve/reject/apply in the
  fixes dialog with progress and a result banner.

### Film Crew and training

- A `training_director` engine for procedure-guide videos: Kokoro or a cloned narrator,
  per-shot control over whether people appear, image-to-video that actually renders.
- Before Create, the LoRA trainer says whether the base model will be downloaded.

### Discord

- `/ask`, channel chat and voice all go through the unified chat engine, so the bot
  answers the way the UI does; the bot listens and talks in voice channels; `/video`
  delivers the finished clip to the channel.

### Privacy and security

- **Generation never leaves the machine**: backend model loads read local registry
  files only and never reach Hugging Face on their own; downloads happen only behind
  an explicit Install.
- ComfyUI binds to loopback and stops pinning host memory.
- Exact host matching and an explicit URL regex in the scout; an arithmetic-only
  calculator tool; batch-image names resolved through `safe_join`; cast-library deletes
  and other destructive media and GPU routes require localhost or the API key.
- Pillow floor raised to 12.3.0 and torch stopped silently undoing it;
  `socket.io-parser` overridden to 4.2.7; the Dependabot queue cleared again (av 18,
  safetensors 0.8, pydantic 2.13, psutil 7, typer 0.27, and the rest).
- CodeQL runs on every push; pull requests need a signed CLA; a pre-commit, commit-msg
  and pre-push guard keeps machine-specific content out of the repository.

### GPU and resources

- Resident models are reclaimable, so admission can free VRAM instead of refusing.
- Cross-process training leases; heartbeat leases under `flock`; eviction only when it
  helps; the GPU power limit is left alone by default.
- The job reaper tolerates ComfyUI probe blips and never steals a live worker's gate.
- The default image model is no longer refused on 32 GB machines, and a RAM-gate
  refusal now says "system RAM (not VRAM)".

### Install, platform and operations

- A curl-able bootstrap installer: `curl -fsSL https://guaardvark.com/install.sh | bash`.
- A platform layer (`scripts/platform/`) that says in one place what this machine can
  do, with macOS in CI; macOS honours the ComfyUI port override, finds a font, and names
  the reconciler that failed.
- Fresh Ubuntu 24.04 installs: Python dev headers before pip, the setuptools pin that
  made PyTorch uninstallable is gone, PyTorch wheels are staged before the working ones
  are removed, the Node major version is verified, the Postgres sudo gate no longer
  needs a tty, and bootstrap survives tmpfs `ENOSPC`, half-installed venvs and
  proxy-only boxes.
- `scripts/heal_backend_venv.sh` re-runs every reconciler the failure sentinel names,
  not only the venv ones (#41).
- Plugins ship disabled by default, with Ollama the exception; `plugin.local.json`
  per-install overrides survive updates; plugin config actually saves; restart waits out
  the cooldown instead of failing half-way.
- Backups dump only the database and install the app is using, and stop following
  plugin symlinks out of the project.
- Redis broker URL and Celery beat heal on stop/start; an abandoned `start.sh` is reaped
  without killing a new boot; the Intel e1000e NIC hang is detected and mitigated before
  heavy downloads.

### Interconnector and connections

- Stable, IP-independent node identity and a server-side client heartbeat daemon.
- Outbound connections with a credential store, publishing, and a publish approval queue.

### MCP and CLI

- `python -m backend.mcp install` writes the server entry into the configs of the agent
  clients it detects; `python -m backend.mcp doctor` self-tests the server and flags stale
  client configs. The server is on the 2.x MCP SDK.
- `/abort` for a wedged chat and stream timeouts that end one; offline recipe
  inspection commands (`recipes list / show / validate`).
- The CLI test suite runs in CI; the `release` workflow publishes to PyPI on tag and
  refuses a tag that disagrees with `VERSION` or a version PyPI already has.

### Desktop agent

- DOM-based verification fast path (fixes 60 s task-timeout blowouts); a window
  fast path for launch gates; the DOM element inventory feeds the decision prompt.
- Servo calibration restored with a live Gemma4 fit; truth injection and
  validation-gated calibration in the learning stack.
- Basic browser-navigation recipes and a YouTube-comment recipe.

### Documentation

- `docs/HARDWARE.md` — what runs CPU-only, on 8–12 GB, on the 16 GB target, and beyond.
- `AGENT_MENTAL_MODEL.md` — chat versus agent versus Swarm.
- The README repositioned around the whole platform, with the walkthrough series;
  `CONTRIBUTING.md` carries the comment and portability standards.
- The knowledge index documented, with the claims that were aspirational corrected.

### Known limitations

- Python 3.12 only; the ML wheels for 3.13/3.14 are still missing upstream.
- MiniMax H3 on a 16 GB card is correct but slow: it runs at the template's 20 steps
  with no distilled speed LoRA and no SageAttention path, and a tester measured about
  12 minutes for a 3 s clip on an RTX 5060 Ti. Both accelerations are tracked for the
  next release.
- The Creator profile (#114) — the media-creation workflow with the agent, index,
  outreach and automation subsystems one setting away — is designed and not yet built.
