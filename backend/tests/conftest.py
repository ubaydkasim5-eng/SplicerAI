import os

# Never read backend/.env in tests: a real key there would make the suite spend live API requests.
os.environ["SPLICER_DOTENV"] = "0"
