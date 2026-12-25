"""A request typed into a code cell is told apart from Python with a mistake, by parsing and simple word rules."""
import pytest

from tq_arena.plain_words import is_request

REQUESTS = [
    'Show top 50 stocks data in size in s&p',
    'plot sales by region',
    'Plot revenue',
    'show me the first 10 rows',
    'make a chart',
    'plot by_region as bars',
    'try a pie chart instead',
    "Add a column 'margin' = price * 0.2",
    'bar chart of the sales, please',
    'What is the average price?',      # IPython alone would read the last word with ? as a request for help
    'which region sells the most gadgets?',
    'what is price?',
    'who sells the most gadgets',      # who, time, load and save are also IPython commands
    'time series of revenue per month',
    'load the csv file and draw a line chart',
    'for each region show the total',  # starts with a word of Python
    'for sales in Europe show the total',
    'import the sales file and show the first rows',
    'print the top 10 rows',
    'return the largest value per region',
    'if the price is above 5 mark the row red',
    'show regions with revenue > 500',
    'products where units >= 80 and price < 5, as a table',
    'Draw "Widget" and "Gadget" as two lines',
    'read sales.csv and show the totals',
    "what's the region's best month",
    'use image() to draw the lighthouse at dawn',
    '50 biggest stocks in the S&P',
    'Compare the regions:\n- total revenue\n- average price',
    '# next step\nshow the revenue as a pie chart',
    # German, Spanish, French, Russian, Arabic, Hindi, Korean, Chinese, Japanese
    'Zeige die 50 gr\u00f6\u00dften Aktien im S&P nach Gr\u00f6\u00dfe',
    'Mu\u00e9strame las 50 acciones m\u00e1s grandes',
    'Montre-moi les ventes par r\u00e9gion',
    '\u041f\u043e\u043a\u0430\u0436\u0438 \u043f\u0440\u043e\u0434\u0430\u0436\u0438 \u043f\u043e \u0440\u0435\u0433\u0438\u043e\u043d\u0430\u043c',
    '\u0623\u0638\u0647\u0631 \u0627\u0644\u0645\u0628\u064a\u0639\u0627\u062a \u062d\u0633\u0628 \u0627\u0644\u0645\u0646\u0637\u0642\u0629',
    '\u0915\u094d\u0937\u0947\u0924\u094d\u0930 \u0915\u0947 \u0905\u0928\u0941\u0938\u093e\u0930 \u092c\u093f\u0915\u094d\u0930\u0940 \u0926\u093f\u0916\u093e\u0913',
    '\uc9c0\uc5ed\ubcc4 \ub9e4\ucd9c\uc744 \ub9c9\ub300 \uadf8\ub798\ud504\ub85c \ubcf4\uc5ec\uc918',
    '\u663e\u793a\u6807\u666e500\u6307\u6570\u4e2d\u5e02\u503c\u6700\u5927\u768450\u53ea\u80a1\u7968',  # without spaces this is a valid Python name
    '\u58f2\u4e0a\u3092\u5730\u57df\u5225\u306b\u8868\u793a\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
]
PYTHON = [
    '', '   \n', '# only a note about the sales',
    # typing mistakes: the normal error must come
    'pritn("x"', 'for i in range(3) print(i)', 'x = = 3', 'print "hello to the world"', 'print total', 'import pandas as pd numpy',
    'for x in data print x', 'for each in items print each', 'while not done print x', 'if x > 3 print x', 'for a in data print a', 'def load the file:', 'class Sales Report',
    'return x y', 'retun total, units, price', 'import numpy a np', 'setattrself, key, value)', 'imort numpy as np', 'self layout = layout', 'first_line   center - 0.5 * total', 'raise ValueError"the values need to be unique")', 'else print total', 'lambda x y', 'from pandas import DataFrame as', 'x y', 'a b c d', 'df head', 'df.head 5', '3 x', '1 +',
    'revenue = units times price', 'total = sum of all units', 'text = "show the top 50', 'text = """\nShow the top 50 stocks\n',
    'revenue and units or price and', 'df["a" ', 'x = foo(3  # the total of all regions', 'df.plot(kind="bar"\nplt.show()',
    'import pandas as pd\nshow the top 50 stocks',  # code with one line of words: the error names the line
    # runs
    'df', 'sales_by_region', '\u58f2\u4e0a\u30c7\u30fc\u30bf\u5408\u8a08\u5024 = 3', 'x = 3', 'print("show me the top 50 stocks")', '"show me the top 50"', 'await load()',
    # IPython
    '%timeit x', '%matplotlib inline', '%%bash\necho show me the files', '!ls', '!cat show the file', 'files = !ls', 'df.head()?', 'df?', '?df', 'df.head??',
    'pip install pandas', 'ls data', 'cd my data files',
]


@pytest.mark.parametrize('text', REQUESTS)
def test_plain_words_are_a_request(text):
    assert is_request(text)


@pytest.mark.parametrize('text', PYTHON)
def test_python_and_its_typing_mistakes_are_not_a_request(text):
    assert not is_request(text)


def test_a_known_variable_in_a_script_without_spaces_runs():
    assert is_request('\u5730\u57df\u5225\u58f2\u4e0a\u30c7\u30fc\u30bf') and not is_request('\u5730\u57df\u5225\u58f2\u4e0a\u30c7\u30fc\u30bf', {'\u5730\u57df\u5225\u58f2\u4e0a\u30c7\u30fc\u30bf'})


def test_a_long_text_is_decided_fast():
    import time
    start = time.monotonic()
    assert is_request('show the top 50 stocks and their size\n' * 5000)
    assert not is_request('x = (' * 40000)
    is_request('show "it ' * 20000), is_request('a' * 200000 + ' b')
    assert time.monotonic() - start < 5
