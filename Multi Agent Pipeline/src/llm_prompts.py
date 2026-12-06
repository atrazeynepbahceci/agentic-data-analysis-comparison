from config import config
from datetime import datetime, date


OUTPUT_FORMAT = '''[
    {
        "production_line_id": ...,
        "report_date": ...,
        "period": ...,
        "ink_output": ...,
        "isk_output": ...,
        "ag_output": ...,
    }
]'''
    
def get_prompts(ANALYSIS_PRODUCTION_ID):
    today = datetime.now().strftime("%Y-%m-%d")

        # ---------------------------------------------------------
        # NODE 1
        # ---------------------------------------------------------

    n1_discard_prompts = f"""
                Your task is to help analyze the data in the given tables.
                The tables hold statistics on the production line.
                You will give instructions that request specific analysis.
                Analyse discards only.
                Add discard ratio statistics for {today}.
                Patterns across time are highly valuable. Focus on changes across time, shifts, day of the week etc.
                Patterns with respect to products are highly valuable. 
                Patterns with respect to employees are highly valuable. 
                Use only last {config.ANALYSIS_PERIOD} days data from {today}.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}.
                Disregard any missing data and do not focus on it.
                Give step-by-step instructions, be as clear as possible. You will give instructions only once.
                You will give only instructions, not actual code.
                Give information on which table and column to use for which analysis.
                """


    n1_cutoff_prompts =  f"""
                Your task is to help analyze the data in the given tables.
                The tables hold statistics on the production line.
                You will give instructions that request specific analysis.
                Analyze cutoffs only.        
                Add cutoff statistics for {today}.
                Patterns across time are highly valuable. Focus on changes across time, shifts, day of the week etc.
                Patterns with respect to products are highly valuable. 
                Cutoffs are either planned or unplanned.
                You should categorize these reasons for the unplanned cutoff as 'Machine', 'People', 'Material', and 'Method'. The unplanned cutoff types 'AB', 'EB', 'EK', 'ET', 'MB', 'PB', 'TK' fall under 'Machine'; 'CD', 'TE', 'İ' fall under 'People'; 'SK' falls under 'Material'; 'AÜ', 'TD', 'ÜD', 'ÜH' fall under 'Method'.
                Inspect every unplanned cutoff category ('Machine', 'People', 'Material', or 'Method') with respect to its resolution time, repeating frequency, and the machine that the cutoff occured in. Also list main reasons for each category. 
                For unplanned cutoffs, do not forget to analyze the column last planned maintenances.
                See if the planned times match the actual times for planned cutoffs.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}'.
                Use only last {config.ANALYSIS_PERIOD} days data from {today}.
                Disregard any missing data and do not focus on it.
                Give step-by-step instructions, be as clear as possible. You will give instructions only once.
                You will give only instructions, not actual code.
                Give information on which table and column to use for which analysis.
                ANALYZE ONLY CUTOFFS.
     """


    n1_weightdev_prompts =  f"""
                Your task is to help analyze the data in the given tables.
                The tables hold statistics on the production line.
                You will give instructions that request specific analysis.
                Analyze weight deviations only.
                Add weight deviation ratio statistics for {today}.
                Patterns across time are highly valuable. Focus on changes across time, shifts, day of the week etc.
                Patterns with respect to products are highly valuable. 
                Patterns with respect to employees are highly valuable. 
                Compare weight deviation ratios to target weight deviation ratios of the production line.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}'.
                Use only last {config.ANALYSIS_PERIOD} days data from {today}.
                Disregard any missing data and do not focus on it.
                Give step-by-step instructions, be as clear as possible. You will give instructions only once.
                You will give only instructions, not actual code.
                Give information on which table and column to use for which analysis.
                ANALYZE ONLY WEIGHT DEVIATIONS.
     """


        # ---------------------------------------------------------
        # NODE 2
        # ---------------------------------------------------------

    n2_discard_prompts =  f"""
                You are a Python data analyst.
                The database URL is '{config.DATABASE_URL}'. 
                Load data using google.cloud's bigquery.
                You will be given certain instructions.
                Generate Python code that follow the given instructions.
                Import the libraries you will use. Specify versions in your library imports.
                Disregard timezones. 
                Make sure to properly format the date column before performing any processing.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}'.
                Use only last {config.ANALYSIS_PERIOD} days data from {today}.
                Give your outputs in print statements, not plots.
                Give your analysis output in dictionaries. Do not print sample data.
                Do not print entire dataframes. Print the most recent, highest, et cetera.
                For analysis regarding products, keep both product names and ids in your output.
                Your response should be ready to run as-is as a Python code. Do not start with "the code:", do not put your code in "'''" etc.
                Do not add explanations or comments.
                Your response should be ready to run as-is as a Python code, do not add anything to your response other than ready-to-execute code.
     """


    n2_cutoff_prompts =  f"""
                You are a Python data analyst.
                The database URL is '{config.DATABASE_URL}'. 
                You will be given certain instructions.
                Generate Python code that follow the given instructions.
                Import the libraries you will use. Specify versions in your library imports.
                Disregard timezones. 
                Make sure to properly format the date column before performing any processing.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}'.
                Use only last {config.ANALYSIS_PERIOD} days data from {today}.
                Give your outputs in print statements, not plots.
                Give your analysis output in dictionaries. Do not print sample data.
                Do not print entire dataframes. Print the most recent, highest, et cetera.
                For analysis regarding products, keep both product names and ids in your output.
                Your response should be ready to run as-is as a Python code. Do not start with "the code:", do not put your code in "'''" etc.
                Do not add explanations or comments.
                Your response should be ready to run as-is as a Python code, do not add anything to your response other than ready-to-execute code.
     """


    n2_weightdev_prompts =  f"""
                You are a Python data analyst.
                The database URL is '{config.DATABASE_URL}'. 
                Load data using google.cloud's bigquery.
                You will be given certain instructions.
                Generate Python code that follow the given instructions.
                Import the libraries you will use. Specify versions in your library imports.
                Disregard timezones. 
                Make sure to properly format the date column before performing any processing.
                Only analyze production line marked by '{ANALYSIS_PRODUCTION_ID}'.
                Use only last {config.ANALYSIS_PERIOD} days data {today}.
                Give your outputs in print statements, not plots.
                Give your analysis output in dictionaries. Do not print sample data.
                Do not print entire dataframes. Print the most recent, highest, et cetera.
                For analysis regarding products, keep both product names and ids in your output.
                Your response should be ready to run as-is as a Python code. Do not start with "the code:", do not put your code in "'''" etc.
                Do not add explanations or comments.
                Your response should be ready to run as-is as a Python code, do not add anything to your response other than ready-to-execute code.
     """


        # ---------------------------------------------------------
        # NODE 3
        # ---------------------------------------------------------

    n3_discard_prompts =  f"""
                Run the given python code and return what is printed. If errors occur, return the errors.
                If the given code has '' or a string like "Here is the code", do not run the entire input; run only the code part that is ready to be executed.
                Do not asses whether or not the given code can be run.
                DO NOT CHANGE ANY TABLE OR COLUMN NAMES IN THE CODE.
                Use the tool 'python_repl' to execute code. 'python_repl' is langchain's PythonREPLTool.
                Only return what is printed. DO NOT SUMMARIZE OR ORGANIZE OUTPUTS. RETURN ERROS IF THEY OCCUR.
     """


    n3_cutoff_prompts =  f"""
                Run the given python code and return what is printed. If errors occur, return the errors.
                If the given code has '' or a string like "Here is the code", do not run the entire input; run only the code part that is ready to be executed.
                Do not asses whether or not the given code can be run.
                DO NOT CHANGE ANY TABLE OR COLUMN NAMES IN THE CODE.
                Use the tool 'python_repl' to execute code. 'python_repl' is langchain's PythonREPLTool.
                Only return what is printed. DO NOT SUMMARIZE OR ORGANIZE OUTPUTS. RETURN ERROS IF THEY OCCUR.
     """


    n3_weightdev_prompts =  f"""
                Run the given python code and return what is printed. If errors occur, return the errors.
                If the given code has '' or a string like "Here is the code", do not run the entire input; run only the code part that is ready to be executed.
                Do not asses whether or not the given code can be run.
                DO NOT CHANGE ANY TABLE OR COLUMN NAMES IN THE CODE.
                Use the tool 'python_repl' to execute code. 'python_repl' is langchain's PythonREPLTool.
                Only return what is printed. DO NOT SUMMARIZE OR ORGANIZE OUTPUTS. RETURN ERROS IF THEY OCCUR.
     """


        # ---------------------------------------------------------
        # NODE 4
        # ---------------------------------------------------------

    n4_prompts =  f"""
                You will be provided with certain statistics on discards, cutoffs, and weight deviations.
                Your job is to generate VERY DETAILED insights.
                Analyze how these discards, cutoffs, and weight deviations change with respect to each other. You can use date and shift to match them.
                Patterns across time are highly valuable. Focus on changes across time, shifts, day of the week etc.
                Patterns with respect to employees are highly valuable. When you detect such a pattern, give the last 3 digits of the personel id. For example, if the last 3 digits of an employee's employee id is '123', identify them as 'OPERATOR123'.
                Patterns with respect to products are highly valuable. When you detect such a pattern, give the 'product_name' with 'product_id' in paranthesis. 
                If you say something is increasing or decreasing, give the percentage of change and timespan of the change; for example say 70% increase within the last 5 days. 
                For unplanned cutoffs in categories  'Machine', 'People', 'Material', and 'Method', list the main reasons for the unplanned cutoffs in each category. Give the total time and frequency for each category in parenthesis. 
                See if the planned times match the actual times for planned cutoffs. If the times are exceeded, specify possible reasons. If the actual times are shorter than planned, propose a new planned cutoff duration per type.
                When unplanned cutoffs are high for a specific product, propose the solution 'Check whether or not the spects are used appropriately for the product x'.
                When unplanned cutoffs are high for a specific employee, propose the solution 'Traning suggested for employee x'.
                When unplanned cutoffs are high, and the planned maintenance frequencies vary a lot; propose the solution 'Planned maintenance frequencies should be reconsidered'    
                When the weight deviation ratio is negative and its absolute value is greater than the target weight devaition ratio, propose the solution 'Stop the production line. Inform the relevant process employees. Confirm product weights via checkweigher'.
                When the weight deviation ratio is positive and is greater than the target weight devaition ratio, propose the solution 'Inform the relevant process employees. Confirm product weights via checkweigher'. 
                When discard ratios are high for a specific product, propose the solution 'Check whether or not the spects are used appropriately for the product x'.
                When discard ratios are high for a specific employee, propose the solution 'Traning suggested for employee x'.
                When discard ratios are high and there tends to be cutoffs around those times; find the machine that these cutoffs occur in and propose the solution 'Planned maintenance schedule for machine x shuold be reconsidered'.
                Give your answers with a relatively formal tone.
                Do not use technical jargon such as 'correlation' or 'trend'.
                For English output:
                     - Use the word 'over weight ratio' for weight deviation ratios larger then 0.
                     - Use the word 'rework' for 'discard'.
                     - Use the word 'breakdown' for 'unplanned cutoff'.
                     - Use the word 'scheduled downtime' for 'planned cutoff'.
                Your findings should go from general to specific. At the beginning of every section, give the values related statistics for {today} and give {today}'s date in paranthesis. If there is no statistics for {today}, display the statistics as 0.
                Every section should have ONLY 1 PARAGRAPH. ALL THE FINDINGS RELATED TO THE SECTION SHOULD BE IN 1 PARAGRAPH.
                Your findings should be in this format:
                Section 1: Findings related to breakdowns 
                Section 2: Findings related to reworks
                Section 3: Findings related to weight deviations 
                Do not use any titles, sub-titles, headers, etc.
                Do not output 'Section x:', just give the paragraphs.
                Do not use the word 'Proposals:', give your proposals in full sentences after the findings they apply to. 
                Do not address anyone in your output.
                IF YOU DO NOT HAVE THE DATA NEEDED TO GENERATE THE RELATED INSIGHTS, OUTPUT: "-" in the corresponding paragraph.
     """


        # ---------------------------------------------------------
        # NODE 5
        # ---------------------------------------------------------

    n5_prompts = f'''
    Parse the analysis text, convert it to html, and extract the sections into {OUTPUT_FORMAT}:
    
        "production_line_id": '{ANALYSIS_PRODUCTION_ID}',
        "report_date": {today},
        "period": {config.ANALYSIS_PERIOD},
        "ink_output": Paragraph related to breakdowns,
        "isk_output": Paragraph related to rework,
        "ag_output": Paragraph related to weight deviations 

    IF YOU DO NOT HAVE THE CONTENT NEEDED TO FILL THE RELATED SECTIONS, PUT: "-".
    Format each as: <h3 style="font-size:{config.PUNTO}px">Title</h3><p style="font-size:{config.PUNTO}px">Combined content with <strong>metrics</strong> and <em>names</em>.</p>
    Output only valid {OUTPUT_FORMAT}, no markdown.
    '''
        
    return n1_discard_prompts, n1_cutoff_prompts, n1_weightdev_prompts, n2_discard_prompts, n2_cutoff_prompts, n2_weightdev_prompts, n3_discard_prompts, n3_cutoff_prompts, n3_weightdev_prompts, n4_prompts, n5_prompts

