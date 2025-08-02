# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Russian Telegram bot for an aesthetic medicine supplies business. The bot acts as a personal manager for customers, helping them place orders for cosmetic fillers and related products. It integrates with RetailCRM for order management and Google Sheets for product catalog data.

## Development Commands

```bash
# Install dependencies
pip3 install -r requirements.txt

# Run the bot
python "работает с заказами через экстернал айди. не трогай copy 2.py"
```

Note: The main bot file has a Russian filename that should not be modified.

## Key Dependencies

- `python-telegram-bot` - Telegram Bot API
- `gspread` + `oauth2client` - Google Sheets integration  
- `requests` - RetailCRM API calls
- `openai` - GPT-4 integration for conversation handling
- `python-dotenv` - Environment variables management

## Configuration Files

The bot requires these configuration files (not in git):

- `config.json` - API keys and configuration
- `gspread_credentials.json` - Google service account credentials
- `offers_map.json` - Product name to CRM offer ID mapping

Environment variables are used for secrets:
- `telegram_token`
- `retailcrm_api_key` 
- `retailcrm_url`
- `google_sheet_name`
- `openai_api_key`
- `openai_model`
- `moysklad_username` (optional)
- `moysklad_password` (optional)

## Architecture

### Core Flow
1. Customer sends message via Telegram
2. Bot uses GPT-4 to understand intent and extract order details
3. Product lookup via Google Sheets catalog and offers_map.json
4. **Inventory check via МойСклад API (if configured)**
5. Customer creation/update in RetailCRM with external ID mapping
6. Order creation in RetailCRM with dialog history

### Key Components

**Customer Management**
- `find_customer_in_crm()` - Searches by phone or telegram_id
- `create_or_update_customer_in_crm()` - Uses external ID pattern `tg-{telegram_user_id}`
- `fix-external-ids` API call to link existing customers

**Product Catalog**
- Google Sheets contains product data with synonyms
- `offers_map.json` maps product names to CRM offer IDs
- Price calculation with bulk discount (3+ items)

**Inventory Management (МойСклад Integration)**
- Real-time stock checking via МойСклад API
- Security limits: orders >30 items require manual approval
- Smart availability messages without revealing exact quantities
- Integration via `moysklad_client.py` module

**Order Processing**
- GPT-4 extracts structured order data as JSON
- Upsell flow with additional products
- Date parsing (Russian weekdays, relative dates)
- Dialog history saved to CRM orders

**LLM Integration** 
- System prompt defines bot personality and behavior
- Context includes customer history for returning users
- JSON response format for order completion
- Temperature 0.1 for consistent responses

## Data Files

- `catalog_crm.csv` and `pricebotaf1 - Лист1 (1).csv` - Product catalog exports
- `offers_map.json` - Maps 600+ product name variations to CRM offer IDs

## Important Patterns

- External ID pattern: `tg-{telegram_user_id}` for all CRM customer records
- Phone normalization to +7 format
- Russian date parsing with pretty formatting
- Dialog history preservation in order comments
- Error handling with user-friendly Russian messages