# 2. Two agents design and review an SVG

Goal: a short discussion with a visible artifact and a human making the decisions.
The sandbox already has `@designer` and `@reviewer`; for real models, save two
profiles, create a Room and add participants with those names.

In **Room settings > Rules**, set Speakers to 1, Follow-ups to 0 and the chair to designer. Follow-ups means the
maximum model-triggered replies after your message, not extra human messages.
Zero makes this walkthrough easy to direct. "Why these speakers?" explains routing;
it is not a model's hidden reasoning.

Send these messages one at a time:

```text
@designer Design a friendly bicycle delivery badge. Return one self-contained
SVG code block, 360 by 240, with a bicycle, parcel and a short readable title.
Use no scripts, external images, fonts or network resources. Keep it simple.
```

```text
@reviewer Review the badge for contrast, readable text and clarity at phone size.
Name at most three concrete improvements. Do not rewrite the SVG yet.
```

```text
@designer Apply the review and return the complete improved SVG in one code block.
Explain in two bullets what changed.
```

Open the drawing. **More > Versions** compares it with the first one. Tighter spacing
and Fold all in the Room menu help to focus on the last message.
Try Stop during a reply to see how partial work is retained.

Finally choose **Summarise** in the Room, or send `/synthesize`, to ask the chair to merge the discussion. A synthesis
can summarise rather than reproduce the SVG; the last designer artifact remains
the deliverable. With scripted sandbox participants, replies only exercise the
thread controls and will not create a meaningful badge. Use real models for SVG.
