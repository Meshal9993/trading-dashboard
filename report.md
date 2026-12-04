# IST 402 — Assignment 4, Part 4.3
## AI-Assisted Automated Trading and Interaction

**Student:** Meshal Alqufaidi

**GitHub Repository:** https://github.com/Meshal9993/trading-dashboard

**Branch:** part4-3

**Submitted Version Commit SHA:** 4adfada6faaecb1ac54cc9253e8085fbb89c51f7

## 1. Project Overview

For Part 4.3, I improved my trading dashboard by adding artificial intelligence features. The goal of this part was to help the application analyze market data, suggest trading decisions, review those decisions, and support simulated trading.

I also added a chatbot, chart image analysis, and a live voice interface. The application continues to use Vue 3 for the frontend, FastAPI for the backend, and SQLite to save information.

All trading in this project is simulated. The application does not place real trades.

## 2. Completed Features

### AI Decision API

I created an AI Decision API that uses saved market data, SMA indicators, and the simulated trading account.

The system can request three trading decisions: Buy, Sell, or Hold. It also saves the decision, explanation, and related market information in SQLite.

Before accepting a decision, Python checks the response to make sure it is valid. For example, the application rejects incorrect responses, unsupported symbols, and orders that do not have enough money or shares.

### Independent AI Review

I added a second AI reviewer to check the proposed trading decision.

The reviewer uses the same saved market information as the first model. It can approve or reject the proposal and explain its answer.

Python also performs its own safety checks. Even when the two AI models approve a trade, Python can reject it if the trade is not valid.

### Automated Trading Bot

I connected the decision system to the paper trading simulation.

The trading bot uses SMA crossover signals, AI decisions, and review results before taking a simulated action.

I added Start and Stop buttons so users can control the bot. The system also prevents duplicate trades and records actions in SQLite.

The dashboard shows decisions, simulated transactions, account balances, and profit or loss.

### AI Chatbot

I added a chatbot that helps users understand the trading dashboard.

Users can ask questions about saved market data, SMA indicators, trading decisions, and simulated account activity.

The chatbot receives information from the application instead of answering without context. It cannot directly execute trades.

### Vision AI

I added a feature that captures an image of the trading chart.

The application connects the chart image with a saved market snapshot. The vision system can use this information to explain the chart and SMA indicators.

The image analysis is separate from the trading execution system.

### Live Voice Interface

I added a voice interface using WebRTC.

The interface includes microphone controls, Start and Stop buttons, connection information, and error handling.

The voice system is designed to help users ask questions about saved trading decisions and account results. It has read-only access and cannot place trades.

The interface and its failure handling were tested with simulated voice connections. A real microphone and live spoken response have not yet been verified.

## 3. Design Decisions

One important design decision was keeping Python responsible for trading safety. AI models can suggest decisions, but their responses do not automatically become orders.

I also used frozen snapshots of market data. This means the application saves the information used for a decision, even if market data changes later.

SQLite records the decisions, reviews, simulated actions, and results. This makes it easier to understand what happened.

The automated bot uses the existing paper trading system from Part 4.2. It does not connect to a real brokerage account.

I also separated the mock AI providers from the real OpenAI providers. This allowed me to develop and test the application without paying for every test.

## 4. Development Process

I completed this project in several stages.

First, I added the Decision API and saved market snapshots. Next, I created the chatbot and chart image analysis features.

After that, I added an independent review system. I then connected the approved decisions to the automated simulated trading bot.

I also developed the WebRTC voice interface and added controls for connection failures and session cleanup.

Finally, I prepared real OpenAI provider connections and added request limits, usage records, and additional safety checks.

I tested each major feature before moving to the next stage.

## 5. Testing and Verification

I tested the application using automated backend, frontend, and browser tests.

**Final Stage 6A verification results:**

- Backend: 715 tests passed.
- Frontend: 208 tests passed.
- Production build: passed.
- Five browser regression workflows: passed.
- Credential and database protection checks: passed.

The tests included invalid AI responses, unavailable providers, duplicate decisions, trading safety checks, and saved data after restart.

For the automated trading bot, I verified the instructor's paper trading example. The account completed three simulated fills and ended with $1,025 in cash and $25 in realized profit.

I also tested that Stop can prevent pending orders and late AI responses from causing simulated trades.

For the voice system, I tested connection failures, Stop behavior, and cleanup using mock WebRTC connections.

During live-verification preparation, the application successfully authenticated to the provider using a non-inference request. I also prepared a historical AAPL snapshot and a matching chart image.

However, I did not complete paid AI inference or a real live voice session. Therefore, the successful automated tests do not prove that real model responses and microphone audio work correctly.

## 6. Limitations

The main limitation is that most functional testing used mock AI providers instead of live models.

The real analyst, reviewer, chatbot, and vision adapters were prepared, but their actual model responses were not verified during the completed tests.

The live voice interface was also tested using simulated browser connections. Actual microphone input, spoken output, and remote session closure still need verification.

The application currently focuses on AAPL. Trading remains simulated and assumes simplified execution conditions, including no trading fees or slippage.

The automated bot requires an active application environment and uses safety controls that limit when simulated trades are allowed.

These limitations mean the project demonstrates the system design and tested application behavior, but not a fully verified live AI trading workflow.

## 7. Supporting Documentation and Evidence

**GitHub repository:** https://github.com/Meshal9993/trading-dashboard

**Source branch:** part4-3

Supporting project files:

- [README](https://github.com/Meshal9993/trading-dashboard/blob/part4-3/README.md)
- [Design Documentation](https://github.com/Meshal9993/trading-dashboard/blob/part4-3/docs/design.md)
- [Design Pipeline](https://github.com/Meshal9993/trading-dashboard/blob/part4-3/docs/design-pipeline.md)
- [Verification Results](https://github.com/Meshal9993/trading-dashboard/blob/part4-3/docs/verification.md)
- [Stage 1 — Decision API Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage1)
- [Stage 2 — Chatbot and Vision Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage2)
- [Stage 3 — Independent Review Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage3)
- [Stage 4 — Automated Trading Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage4)
- [Stage 5 — Voice Interface Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage5)
- [Stage 6 — Final Verification Evidence](https://github.com/Meshal9993/trading-dashboard/tree/part4-3/docs/evidence/part4-3/stage6)

## 8. Demonstration Video

**Video:** [Part 4.3 Final Demonstration](https://github.com/Meshal9993/trading-dashboard/blob/part4-3/docs/evidence/part4-3/final-demo.mov)

The demonstration video is 48.66 seconds long. It shows the Part 4.3 dashboard, saved market data, timeframe and SMA controls, feed status, and simulated-account panel.

The video and supporting evidence are stored in the GitHub repository.

## 9. Conclusion

Part 4.3 helped me learn how AI can be connected to a trading application.

I learned how to create AI decision systems, check model responses, use saved market information, and connect decisions to simulated trading.

I also learned how to add a chatbot, chart image analysis, and a voice interface.

The most important lesson I learned is that AI decisions should always be checked before they are used in an application, especially when the application involves trading.