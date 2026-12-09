"""Select a small editorial subset without changing research or tracking records."""


def select_article_topics(context, holdings):
    """Prefer actual admitted stock links; keep research order within each tier."""
    topics = context['hotspots']
    with_stocks = [topic for topic in topics if topic.get('stock_links')]
    without_stocks = [topic for topic in topics if not topic.get('stock_links')]
    limit = 3 if len(with_stocks) >= 3 else 2
    chosen = (with_stocks + without_stocks)[:limit]
    symbols = {link['symbol'] for topic in chosen for link in topic.get('stock_links', [])}
    new = [row for row in context['new_stocks'] if row['symbol'] in symbols]
    introduced = {row['symbol'] for row in new}
    # A new buy/watch stock omitted from the featured topics still belongs in the table.
    tracking = [row for row in holdings.values()
                if row.get('tracking_status') in {'watch', 'buy'} and row['symbol'] not in introduced]
    return dict(context, hotspots=chosen, new_stocks=new, tracking_signals=tracking,
                available_hotspot_count=len(topics), editorial_hotspot_count=len(chosen))
