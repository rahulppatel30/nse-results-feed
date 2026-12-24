# nse-results-feed
A permanent list of quarterly results filed at the National Stock Exchange of India.

NSE's public feed shows only the last 20 filings. `collect.py` looks at it through the day and saves every filing with its figures in `data/results_YYYY-MM.csv`. `period_days` is the length of the period the figures cover. Times are India time.

Public exchange data only. Not investment advice.
