"""One fixed list of business areas, so that all companies are described in the same words.

CATEGORIES            all business areas; those of one group (one line of GROUPS) are similar businesses
are_same(a, b)        True if both are the same kind of business
are_similar(a, b)     True if two different areas belong to the same group
main_areas(industry)  the areas that an industry of Yahoo stands for, such as ["Cars"] for "Auto Manufacturers"

To change the comparison, change the lists here: move an area to another line or add a new one.
"""
import re

GROUPS = [line.split("; ") for line in """
Cars; Vans; Trucks and buses; Motorcycles
Farm and construction machines; Mining machines
Car parts and tyres
Car dealers and used cars
Vehicle financing and leasing; Consumer loans and credit cards; Mortgages; Equipment rental and leasing
Retail banking; Business banking
Investment banking and trading; Stock exchanges and financial data
Asset management; Wealth management
Payment services
Life and health insurance; Medical insurance; Property and casualty insurance; Specialty insurance; Insurance brokerage
Property and casualty reinsurance; Life and health reinsurance
Aircraft and engines; Defence; Space
Trains and rail technology; Ships
Industrial machinery; Industrial automation; Tools; Pumps, valves and compressors
Air conditioning and heating; Refrigeration
Lifts and escalators; Building technology and security
Electrical equipment and power grids; Power plants and turbines; Solar and wind equipment; Batteries
Medical devices; Medical imaging; Laboratory equipment and diagnostics; Medical supplies
Diabetes and obesity medicines; Heart and kidney medicines; Cancer medicines; Immunology and respiratory medicines; Neuroscience medicines; Eye medicines; HIV and infection medicines; Vaccines; Rare and blood disease medicines; Bone medicines; Generic medicines; Other medicines
Over-the-counter medicines and vitamins; Cosmetics and personal care; Household products
Hospitals and care; Medicine wholesale; Pharmacies; Contract research and manufacturing for medicines
Animal health
Processors and AI chips; Memory chips; Analogue and power chips; Wireless and network chips; Chip manufacturing for others
Semiconductor production equipment
Electronic components
Smartphones; Computers and servers; Consumer electronics; Household appliances; Printers and office equipment
Network and telecom equipment
Business software; Cybersecurity; IT services and consulting; Cloud computing
Video games; Films, television and streaming; Music; Books, newspapers and information services
Online advertising and search; Social media; Advertising agencies
Online shops and marketplaces; Department stores and general retail; Fashion shops; Home and DIY shops; Specialist shops
Food and grocery shops; Food wholesale
Mobile and fixed-line networks; Cable and satellite; Telecom towers and data centres
Clothing and shoes; Sportswear; Luxury goods; Watches and jewellery; Glasses and lenses
Packaged food; Dairy products and baby food; Sweets and snacks; Meat and fish; Pet food; Coffee and tea
Beer; Wine and spirits; Soft drinks and water
Tobacco and nicotine
Restaurants; Catering
Hotels; Cruises and travel; Travel booking; Casinos and betting; Theme parks and leisure
Airlines; Airports
Parcels and freight forwarding; Shipping; Railways; Road haulage; Ports and toll roads
Oil and gas production; Oil refining and fuel stations; Oilfield services; Gas pipelines and storage
Electricity generation; Electricity and gas networks; Energy supply to customers; Renewable energy
Water supply; Waste management
Basic chemicals; Specialty chemicals; Plastics; Paints and coatings; Industrial gases
Fertilisers; Seeds and crop protection; Farm products
Steel; Aluminium; Copper and other metals; Iron ore; Coal; Uranium
Gold and silver mining; Diamonds
Cement and building materials; Building products
Construction and engineering; Home building
Paper and wood; Packaging
Homes for rent; Offices and shops for rent; Warehouses for rent; Property services
Staffing and human resources; Business consulting; Security services; Testing and inspection; Cleaning and facility services
Schools and education
Furniture; Toys; Sports and leisure goods
""".strip().splitlines()]
CATEGORIES = [area for group in GROUPS for area in group]
_GROUP = {area: number for number, group in enumerate(GROUPS) for area in group}

# Yahoo's industry | the areas it stands for (the first fitting line counts).
# Industries that are too broad are left out on purpose, and the AI decides alone. In "Specialty Industrial
# Machinery", for example, there are makers of lifts as well as of robots.
INDUSTRIES = [line.split(" | ") for line in """
auto manufacturers | Cars
auto parts | Car parts and tyres
auto & truck dealerships | Car dealers and used cars
recreational vehicles | Sports and leisure goods
farm & heavy construction | Farm and construction machines
insurance.*life | Life and health insurance
insurance.*property | Property and casualty insurance
insurance.*reinsurance | Property and casualty reinsurance
insurance.*special | Specialty insurance
insurance.*broker | Insurance brokerage
insurance.*diversified | Property and casualty insurance; Life and health insurance
healthcare plans | Medical insurance
banks | Retail banking; Business banking
mortgage finance | Mortgages
credit services | Consumer loans and credit cards
asset management | Asset management
capital markets | Investment banking and trading
financial data | Stock exchanges and financial data
aerospace | Aircraft and engines; Defence
tools & accessories | Tools
building materials | Cement and building materials
engineering & construction | Construction and engineering
residential construction | Home building
rental & leasing | Equipment rental and leasing
airlines | Airlines
airports | Airports
railroads | Railways
trucking | Road haulage
marine shipping | Shipping
integrated freight | Parcels and freight forwarding
waste management | Waste management
pollution | Waste management
consulting services | Business consulting
staffing | Staffing and human resources
security & protection | Security services
food distribution | Food wholesale
business equipment | Printers and office equipment
medical devices | Medical devices
medical care | Hospitals and care
medical distribution | Medicine wholesale
diagnostics | Laboratory equipment and diagnostics
pharmaceutical retail | Pharmacies
semiconductor equipment | Semiconductor production equipment
semiconductors | Processors and AI chips; Memory chips; Analogue and power chips; Wireless and network chips; Chip manufacturing for others
electronic components | Electronic components
computer hardware | Computers and servers
communication equipment | Network and telecom equipment
scientific & technical | Laboratory equipment and diagnostics
software | Business software
information technology services | IT services and consulting
solar | Solar and wind equipment
gaming & multimedia | Video games
electronic gaming | Video games
broadcasting | Films, television and streaming
publishing | Books, newspapers and information services
advertising | Advertising agencies
telecom | Mobile and fixed-line networks
internet retail | Online shops and marketplaces
department stores | Department stores and general retail
discount stores | Department stores and general retail
apparel retail | Fashion shops
home improvement | Home and DIY shops
specialty retail | Specialist shops
grocery | Food and grocery shops
apparel manufacturing | Clothing and shoes
footwear | Clothing and shoes
luxury goods | Luxury goods
packaging | Packaging
confectioners | Sweets and snacks
farm products | Farm products
brewers | Beer
wineries | Wine and spirits
non-alcoholic | Soft drinks and water
tobacco | Tobacco and nicotine
restaurants | Restaurants
lodging | Hotels
resorts & casinos | Casinos and betting
gambling | Casinos and betting
travel services | Travel booking
leisure | Sports and leisure goods
education | Schools and education
oil & gas integrated | Oil and gas production; Oil refining and fuel stations
oil & gas e&p | Oil and gas production
oil & gas drilling | Oilfield services
oil & gas equipment | Oilfield services
oil & gas refining | Oil refining and fuel stations
oil & gas midstream | Gas pipelines and storage
thermal coal | Coal
coking coal | Coal
uranium | Uranium
utilities.*renewable | Renewable energy
utilities.*water | Water supply
utilities.*gas | Electricity and gas networks
utilities.*electric | Electricity generation; Electricity and gas networks
utilities | Electricity generation; Energy supply to customers
agricultural inputs | Fertilisers
steel | Steel
aluminum | Aluminium
copper | Copper and other metals
gold | Gold and silver mining
silver | Gold and silver mining
other industrial metals | Copper and other metals
paper & paper | Paper and wood
lumber | Paper and wood
reit.*residential | Homes for rent
reit.*industrial | Warehouses for rent
reit.*mortgage | Mortgages
reit | Offices and shops for rent
real estate services | Property services
real estate | Property services
""".strip().splitlines()]


def are_same(a, b):
    """Two areas called "Other medicines" needn't have anything in common."""
    return a == b and not a.startswith("Other")


def are_similar(a, b):
    return a in _GROUP and _GROUP[a] == _GROUP.get(b) and not are_same(a, b)


def main_areas(industry):
    name = re.sub(r"\s*[\u2014\u2013]\s*", " - ", str(industry or ""))
    return next((areas.split("; ") for pattern, areas in INDUSTRIES if re.search(pattern, name, re.I)), [])
