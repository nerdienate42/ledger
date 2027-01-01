# Receipt scanning

Scanning is optional. Without it, receipts can still be entered by hand, item by item. With it, you take a photo and Ledger fills in the store, the date, each item and its category, and the tax, tips and discounts. Nothing is saved until you've reviewed it.

## Setting it up

Ledger can read photos with AI models on an [Ollama](https://ollama.com) server you run, so your receipts stay on your own network, or with an [online AI](#using-an-online-ai) such as Google Gemini.

1. Install Ollama on a computer with a graphics card. It can be the same machine as Ledger, but a graphics card makes reading much faster.
2. Let Ollama accept connections from Ledger's server: set `OLLAMA_HOST=0.0.0.0` in Ollama's settings and restart it.
3. In Ledger, as the administrator, open Settings > Receipts and press *Set up scanning*. Enter Ollama's address, such as `http://192.168.1.50:11434`, and press Connect.
4. Press Install on the recommended models. Ledger asks Ollama to download them, which takes a while: several gigabytes each. You can close the sheet while it works.
5. Choose the models and save.

Ledger only asks Ollama to download a model when the administrator presses Install.

### Which models

| Job | Model that worked best in testing |
|---|---|
| Reads the photo | `qwen3.5:9b` |
| Chooses categories | `ministral-3:8b` |
| Second opinion on categories (optional) | `qwen3.5:9b` |

With a second opinion, a category is only filled in when both models agree; otherwise Ledger asks you. Only models that can see images are offered for reading photos.

## Using an online AI

If you can't run Ollama, the administrator can choose an online service in Settings > Receipts > *Set up scanning*:

- **Google Gemini**: get a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). It's free to start, with a daily limit.
- **OpenAI (ChatGPT)**: get a key at [platform.openai.com/api-keys](https://platform.openai.com/api-keys). Paid by use.
- **Another service** that accepts OpenAI's requests, such as OpenRouter, Groq or LM Studio: enter its address, and a key if it needs one.

Paste the key, press Connect, and choose a model that can see images.

**Receipt photos, their items and your category names then leave your network**, for everyone on your Ledger, including accounts with encryption on. On Gemini's free tier, Google may use what's sent to improve its products, and people may review it. The key is kept in Ledger's database and is never sent back to a browser.

## What it can read

- **Paper receipts.** For a long one, add several photos from top to bottom (up to 4).
- **Screenshots of online orders**: an order's page on a website or in an app, or an order confirmation email. Ledger records the site (such as Amazon) as the store and the day the order was placed, and leaves out recommended products, refunded items and anything listed only as savings. A screenshot of several orders, such as an order history, is turned away: scan one order at a time. Long screenshots are sent in overlapping pieces, because vision models misread or fail on very tall images.
- **Gas pumps**: a photo of the pump's display after filling up. The sale, the amount of fuel and the price check each other.
- **Savings printed under items**, such as Costco's instant savings, go in the Discounts box, and each one comes off its own item's category.
- **Gift cards and store credit**: where part of a purchase was paid that way, the review screen asks whether that part counts as spending, starting with your last choice.

## Reviewing

Ledger remembers the category you give each item, so familiar items are filled in and tucked away, and the review screen shows what's new or doesn't add up: a total that doesn't match, a date to check, or a receipt that looks like one you've already saved. When you save, each category becomes one transaction, with tax, tips and discounts shared between them. You'll get a notification when a receipt is ready, if you've turned notifications on.

## Privacy

Photos go from your browser to Ledger to the AI you chose: your Ollama server, or an online service. They go nowhere else. They're stored encrypted like the rest of your budget (if your account has encryption on) and erased 60 days after scanning; the items stay.
