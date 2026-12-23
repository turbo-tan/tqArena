# 3. Ask documents, and check the evidence

Goal: distinguish a retrieved passage from a model's unsupported guess.

1. Open **Library > Collections** and make a **New collection** named "Lumen Bikes demo". No embedding server or vector database is required.
2. **Add a document**: [product.md](documents/product.md) and [delivery.md](documents/delivery.md).
   The sandbox already contains these documents, so do not upload them twice there.
3. Search the collection for `battery warranty`. Open the source chunk and check
   that it says **18 months**; the bicycle's **24 months** is a deliberate trap.
4. On the card **This chat uses**, choose **Change**, tick the collection and Save.
5. With a real model, send:

```text
Using only my selected documents, explain the battery warranty, delivery window,
and who pays return shipping for a change-of-mind return. Cite the source for
each fact. State explicitly if the documents do not provide an answer.
```

Expected supported facts: 18 months, 4 to 6 business days after payment confirmation,
and the customer pays change-of-mind return shipping. Open each [K1]/[K2] link;
source ordering can vary. A citation is useful only if the passage supports the fact.

Now ask:

```text
What is the price of a replacement LB-42 battery? Do not estimate.
```

Expected: the documents do not specify it. Reject an invented price, even when
it has a citation. This is a manual answer-quality exercise, not a benchmark.

Start a new conversation without selecting the collection to see that retrieval
is opt-in. The model may still know the brand name from messages in an old thread,
so use a genuinely new conversation for this comparison. Deleting a document
prevents future retrieval; it does not erase quotations in previous answers.

![The seeded fictional collection in the Library](../screenshots/knowledge.png)
